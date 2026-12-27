"""Opt-in aggregate operator telemetry. No request IDs, raw inputs or public endpoint."""
import asyncio
import json
import logging
import math
import os
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from statistics import median

SAMPLE_LIMIT=512
ROUTES={("POST","/api/questions"):"question",("GET","/api/search"):"search",
        ("POST","/api/documents/upload"):"upload",("POST","/api/documents/notes"):"note"}
PROVIDERS=("openai","gemini")
COUNTERS=frozenset({"answers","abstentions","sqlite_busy","sqlite_error","cloud_fallback","provider_total_timeout"}
    | {f"request_{name}_{status}" for name in ROUTES.values() for status in ("2xx","3xx","4xx","5xx","aborted")}
    | {f"provider_{provider}_{key}" for provider in PROVIDERS for key in
       ("attempts","responses","failures","timeouts","unknown_usage_attempts","known_usage_attempts","input_tokens","output_tokens")})
TIMINGS=frozenset({"retrieval","answer_generation"}|{f"request_{name}" for name in ROUTES.values()})
LOGGER=logging.getLogger("uvicorn.error.studyai_metrics")


def enabled():
    return os.getenv("STUDYAI_MONITORING")=="1"


def peak_rss_bytes():
    try:
        import resource
        if not (sys.platform.startswith("linux") or sys.platform=="darwin"):
            return None
        value=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(value if sys.platform=="darwin" else value*1024)
    except (ImportError,OSError,ValueError):
        return None


def price(provider,kind):
    try:
        value=float(os.environ[f"STUDYAI_{provider.upper()}_{kind}_USD_PER_MILLION"])
        return value if math.isfinite(value) and 0<=value<=1e6 else None
    except (KeyError,ValueError):
        return None


class Metrics:
    def __init__(self):
        self.lock=threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.counters={key:0 for key in sorted(COUNTERS)}
            self.samples={key:deque(maxlen=SAMPLE_LIMIT) for key in TIMINGS}
            self.counts={key:0 for key in TIMINGS}
            self.started=time.monotonic()

    def increment(self,key,value=1):
        if not enabled() or key not in COUNTERS or type(value) is not int or value<0:
            return
        with self.lock:
            self.counters[key]+=value

    def observe(self,key,seconds):
        if not enabled() or key not in TIMINGS or not math.isfinite(seconds) or seconds<0:
            return
        with self.lock:
            self.counts[key]+=1
            self.samples[key].append(seconds*1000)

    @contextmanager
    def timer(self,key):
        if not enabled():
            yield
            return
        start=time.perf_counter()
        try:
            yield
        finally:
            self.observe(key,time.perf_counter()-start)

    def provider_attempt(self,provider):
        if provider in PROVIDERS:
            self.increment(f"provider_{provider}_attempts")

    def provider_result(self,provider,data=None,timed_out=False):
        if provider not in PROVIDERS or not enabled():return
        prefix=f"provider_{provider}_"
        usage=data.get("usage" if provider=="openai" else "usageMetadata") if isinstance(data,dict) else None
        names=("prompt_tokens","completion_tokens") if provider=="openai" else ("promptTokenCount","candidatesTokenCount")
        tokens=[usage.get(name) for name in names] if isinstance(usage,dict) else []
        # Only finite, bounded, integer counters are accepted from untrusted responses.
        known=len(tokens)==2 and all(type(x) is int and 0<=x<=100_000_000 for x in tokens)
        with self.lock:
            self.counters[prefix+("responses" if isinstance(data,dict) else "failures")]+=1
            self.counters[prefix+("known_usage_attempts" if known else "unknown_usage_attempts")]+=1
            if timed_out:self.counters[prefix+"timeouts"]+=1
            if known:
                self.counters[prefix+"input_tokens"]+=tokens[0]
                self.counters[prefix+"output_tokens"]+=tokens[1]

    def snapshot(self):
        with self.lock:
            counters=dict(self.counters)
            counts=dict(self.counts)
            samples={key:list(values) for key,values in self.samples.items() if values}
            seconds=int(time.monotonic()-self.started)
        timings={}
        for key,values in sorted(samples.items()):
            ordered=sorted(values)
            timings[key]={"count":counts[key],"sample_count":len(values),"median_ms":round(median(values),3),
                          "p95_ms":round(ordered[math.ceil(.95*len(values))-1],3)}
        cloud={};cost=0.0;known_cost=True
        for provider in PROVIDERS:
            prefix=f"provider_{provider}_"
            row={key.removeprefix(prefix):value for key,value in counters.items() if key.startswith(prefix)}
            cloud[provider]=row
            if row["attempts"]:
                input_price=price(provider,"INPUT");output_price=price(provider,"OUTPUT")
                if row["attempts"]!=row["known_usage_attempts"] or input_price is None or output_price is None:
                    known_cost=False
                else:
                    cost+=(row["input_tokens"]*input_price+row["output_tokens"]*output_price)/1e6
        cloud["estimated_cost_usd"]=round(cost,8) if known_cost else None
        storage=None
        from app.services.cloud_config import hosted
        if os.getenv("STUDYAI_PRODUCTION_PREFLIGHT")=="1" and not hosted():
            from app.database import DATA_DIR
            from app.services.operations import storage_status
            try:storage=storage_status(DATA_DIR)
            except OSError:pass
        return {"uptime_seconds":seconds,"counters":counters,"timings":timings,"cloud":cloud,
                "process_peak_rss_bytes":peak_rss_bytes(),"storage_capacity":storage}

    def emit(self):
        if enabled():
            LOGGER.info("studyai_metrics %s",json.dumps(self.snapshot(),sort_keys=True,separators=(",",":")))


metrics=Metrics()


async def periodic_metrics():
    try:
        interval=min(3600,max(10,int(os.getenv("STUDYAI_MONITORING_INTERVAL_SECONDS","60"))))
    except ValueError:
        interval=60
    while True:
        await asyncio.sleep(interval)
        metrics.emit()


class MonitoringMiddleware:
    """Only instrument exact, fixed routes; do not retain the scope or body."""
    def __init__(self,app):
        self.app=app

    async def __call__(self,scope,receive,send):
        name=ROUTES.get((scope.get("method"),scope.get("path"))) if scope["type"]=="http" and enabled() else None
        if not name:
            return await self.app(scope,receive,send)
        start=time.perf_counter()
        status=None
        async def measured_send(message):
            nonlocal status
            if message["type"]=="http.response.start":
                status=message["status"]
            await send(message)
        try:
            await self.app(scope,receive,measured_send)
        except Exception:
            # Do not record exception text; the original error path is unchanged.
            if status is None:status=500
            raise
        finally:
            group=f"{status//100}xx" if status is not None and 200<=status<600 else "aborted"
            metrics.increment(f"request_{name}_{group}")
            metrics.observe(f"request_{name}",time.perf_counter()-start)
