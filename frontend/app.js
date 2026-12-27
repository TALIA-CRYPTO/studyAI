/* ==========================================================================
   StudyAI — Frontend Application Logic
   ========================================================================== */

const API = '/api';

// ─── State ───────────────────────────────────────────────────────────────────
let currentTab = 'dashboard';
let chatMessages = [];
let signedIn = false;

// ─── Utility Helpers ─────────────────────────────────────────────────────────

function $(sel) { return document.querySelector(sel); }
function $$(sel) { return document.querySelectorAll(sel); }

function showToast(msg, type = 'success') {
  const container = $('#toastContainer');
  const t = document.createElement('div');
  t.className = `toast toast-${type}`;
  t.textContent = msg;
  container.appendChild(t);
  setTimeout(() => { t.remove(); }, 3500);
}

function openModal(id) { document.getElementById(id).classList.add('active'); }
function closeModal(id) { document.getElementById(id).classList.remove('active'); }

async function apiFetch(path, opts = {}) {
  try {
    const headers = new Headers(opts.headers || {});
    headers.set('X-StudyAI-Request', '1');
    const res = await fetch(API + path, { ...opts, headers, credentials: 'same-origin' });
    if (!res.ok) {
      if (res.status === 401 && signedIn) { location.reload(); }
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail || 'Request failed');
    }
    return res.status === 204 ? null : await res.json();
  } catch (e) {
    showToast(e.message, 'error');
    throw e;
  }
}

function truncate(str, len = 120) {
  if (!str) return '';
  return str.length > len ? str.slice(0, len) + '...' : str;
}

// Encode every untrusted string before interpolating into HTML or attributes.
function escapeHTML(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
  }[ch]));
}

function filetypeBadge(ft) {
  const cls = ft === 'pdf' ? 'badge-pdf' : ft === 'note' ? 'badge-note' : 'badge-txt';
  return `<span class="badge-filetype ${cls}">${escapeHTML(ft.toUpperCase())}</span>`;
}

// Simple markdown-to-HTML (handles headings, bold, italic, lists, blockquotes, hr, code)
function renderMarkdown(text) {
  if (!text) return '';
  let html = escapeHTML(text)
    // headings
    .replace(/^### (.+)$/gm, '<h3>$1</h3>')
    .replace(/^## (.+)$/gm, '<h3>$1</h3>')
    // hr
    .replace(/^---$/gm, '<hr/>')
    // blockquote
    .replace(/^&gt; (.+)$/gm, '<blockquote>$1</blockquote>')
    // bold + italic combos
    .replace(/\*\*\*(.+?)\*\*\*/g, '<strong><em>$1</em></strong>')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\*(.+?)\*/g, '<em>$1</em>')
    // inline code
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    // unordered list items
    .replace(/^\* (.+)$/gm, '<li>$1</li>')
    .replace(/^- (.+)$/gm, '<li>$1</li>')
    // wrap consecutive <li> in <ul>
    .replace(/((?:<li>.*<\/li>\n?)+)/g, '<ul>$1</ul>')
    // newlines to br (but not inside block elements)
    .replace(/\n/g, '<br/>');
  return html;
}

// ─── Tab Navigation ──────────────────────────────────────────────────────────

function switchTab(tab) {
  currentTab = tab;
  $$('.nav-item').forEach(n => n.classList.toggle('active', n.dataset.tab === tab));
  $$('.tab-pane').forEach(p => p.classList.toggle('active', p.id === `pane-${tab}`));

  if (tab === 'dashboard') loadDashboard();
  if (tab === 'library') loadLibrary();
  if (tab === 'search') populateCategorySelects();
  if (tab === 'chat') loadChatHistory();
  if (tab === 'flashcards') populateFlashcardDocSelect();
}

$$('.nav-item').forEach(btn => {
  btn.addEventListener('click', () => switchTab(btn.dataset.tab));
});

// ─── Dashboard ───────────────────────────────────────────────────────────────

async function loadDashboard() {
  try {
    const stats = await apiFetch('/stats');

    $('#statTotalDocs').textContent = stats.total_documents;
    $('#statTotalNotes').textContent = stats.total_notes;
    $('#statTotalChunks').textContent = stats.total_chunks;
    $('#statTotalQuestions').textContent = stats.total_questions;

    // Recent Documents table
    const tbody = $('#recentDocsTableBody');
    if (stats.recent_documents.length === 0) {
      tbody.innerHTML = '<tr><td colspan="4" class="text-center muted">No documents yet. Upload your first study material!</td></tr>';
    } else {
      tbody.innerHTML = stats.recent_documents.map(d => `
        <tr>
          <td>
            <div class="doc-name-cell">
              ${filetypeBadge(d.file_type)}
              ${escapeHTML(truncate(d.title, 40))}
            </div>
          </td>
          <td><span class="category-pill">${escapeHTML(d.category)}</span></td>
          <td>${d.chunk_count || 0}</td>
          <td><button class="btn btn-sm btn-ghost" data-action="inspect" data-doc-id="${Number(d.id)}">Inspect</button></td>
        </tr>
      `).join('');
    }

    // Recent Questions
    const qList = $('#recentQuestionsList');
    if (stats.recent_questions.length === 0) {
      qList.innerHTML = '<div class="empty-state">No questions asked yet. Ask your first question!</div>';
    } else {
      qList.innerHTML = stats.recent_questions.map(q => `
        <div class="question-item" data-action="chat">
          <div class="q-title">"${escapeHTML(truncate(q.question, 60))}"</div>
          <div class="q-snippet">${escapeHTML(truncate(q.answer, 100))}</div>
          <div class="q-meta">
            <span>${escapeHTML(q.created_at)}</span>
            <span class="q-sources-count">${q.sources.length} source(s)</span>
          </div>
        </div>
      `).join('');
    }

    renderPersonalDashboard(stats.study_dashboard);
    // Populate category selects across app
    populateCategorySelects(stats.categories);
  } catch (e) {
    console.error('Dashboard load error:', e);
  }
}

const studyActions = {
  review_due: ['Review due cards', 'You have cards ready for review.', 'flashcards'],
  practice_subject: ['Practice difficult cards', 'Revisit material you found difficult; scheduled reviews remain unchanged.', 'flashcards'],
  revisit_feedback: ['Revisit answers', 'Check questions you rated as needing improvement.', 'chat'],
  add_document: ['Upload material', 'Add study material to start building your knowledge base.', 'upload'],
  create_deck: ['Create a review deck', 'Turn your notes into scheduled revision cards.', 'flashcards'],
  ask_question: ['Ask a question', 'Explore your study material with a cited answer.', 'chat'],
  continue_studying: ['Open library', 'Continue studying your saved material.', 'library']
};
let studyAction = 'continue_studying';
$('#studyActionBtn').addEventListener('click', () => {
  const target = studyActions[studyAction][2];
  if (target === 'upload') openModal('uploadModal');
  else switchTab(target);
});
function renderPersonalDashboard(data) {
  const panel = $('#personalStudyDashboard');
  const body = $('#personalStudyBody');
  body.replaceChildren();
  panel.hidden = !data;
  if (!data) return;
  studyAction = Object.hasOwn(studyActions, data.recommended_action) ? data.recommended_action : 'continue_studying';
  const [label, description] = studyActions[studyAction];
  $('#studyActionBtn').textContent = label;
  $('#studyRecommendation').textContent = description;
  const addSection = title => {
    const section = reviewText('div', '', 'personal-study-section');
    section.appendChild(reviewText('h4', title));
    body.appendChild(section);
    return section;
  };
  const ratings = {helpful:'Helpful',incorrect:'Incorrect',incomplete:'Incomplete',irrelevant:'Irrelevant',incorrect_citation:'Incorrect citation'};
  if (data.reviews) {
    const progress = addSection('Revision progress');
    const r = data.reviews;
    progress.appendChild(reviewText('p', `${r.due} due · ${r.reviewed_today} reviewed today (UTC) · ${r.difficult} need practice`, 'review-notice'));
    for (const subject of r.subjects) {
      const row = reviewText('div', '', 'personal-subject-row');
      row.append(reviewText('strong', subject.category), reviewText('span', `${subject.reviewed}/${subject.total} reviewed · ${subject.difficult} difficult`));
      const meter = document.createElement('progress');
      meter.max = Math.max(subject.total, 1); meter.value = subject.reviewed;
      meter.setAttribute('aria-label', `Reviewed cards: ${subject.category}`);
      row.appendChild(meter); progress.appendChild(row);
    }
    if (!r.subjects.length) progress.appendChild(reviewText('p','No revision cards saved.'));
    if (r.subject_count > r.subjects.length) progress.appendChild(reviewText('p', `Showing ${r.subjects.length} of ${r.subject_count} subjects.`));
    if (data.recent_reviews.length) {
      const recent = addSection('Recently reviewed cards');
      for (const item of data.recent_reviews) {
        recent.append(reviewText('p', item.question, 'personal-activity-title'),
          reviewText('span', `${item.category} · ${item.last_rating} · ${new Date(item.last_review_at * 1000).toLocaleDateString()}`, 'field-hint'));
      }
    }
  }
  if (data.feedback_counts) {
    const feedback = addSection('Answer feedback');
    feedback.appendChild(reviewText('p', Object.entries(ratings).map(([key, value]) => `${value}: ${data.feedback_counts[key] || 0}`).join(' · '), 'review-notice'));
    for (const item of data.recent_feedback) {
      feedback.append(reviewText('p', item.question, 'personal-activity-title'),
        reviewText('span', ratings[item.rating], 'field-hint'));
    }
  }
}

function populateCategorySelects(cats) {
  const selects = ['#libraryCategoryFilter', '#searchCategorySelect'];
  selects.forEach(sel => {
    const el = $(sel);
    if (!el) return;
    const current = el.value;
    // Only repopulate if we have categories
    if (cats && cats.length > 0) {
      el.innerHTML = '<option value="All">All Categories</option>' +
        cats.map(c => `<option value="${escapeHTML(c)}">${escapeHTML(c)}</option>`).join('');
      el.value = current || 'All';
    }
  });
}

// ─── Document Library ────────────────────────────────────────────────────────

async function loadLibrary() {
  const cat = $('#libraryCategoryFilter')?.value || 'All';
  const params = cat && cat !== 'All' ? `?category=${encodeURIComponent(cat)}` : '';

  try {
    const docs = await apiFetch(`/documents${params}`);
    const grid = $('#libraryCardsGrid');

    if (docs.length === 0) {
      grid.innerHTML = '<div class="empty-state">No documents found. Upload a PDF, text file, or create a study note to get started.</div>';
      return;
    }

    grid.innerHTML = docs.map(d => {
      const tags = d.tags ? d.tags.split(',').map(t => t.trim()).filter(Boolean) : [];
      return `
        <div class="doc-card">
          <div class="doc-card-top">
            <div class="doc-card-title">${escapeHTML(d.title)}</div>
            ${filetypeBadge(d.file_type)}
          </div>
          <span class="category-pill">${escapeHTML(d.category)}</span>
          <div class="doc-tags">
            ${tags.map(t => `<span class="tag-chip">${escapeHTML(t)}</span>`).join('')}
          </div>
          <div class="doc-card-stats">
            <span>Chunks: <b>${d.chunk_count || 0}</b></span>
            <span>Words: <b>${d.word_count.toLocaleString()}</b></span>
            <span>Chars: <b>${d.char_count.toLocaleString()}</b></span>
          </div>
          <div class="doc-card-actions">
            <button class="btn btn-sm btn-primary" data-action="inspect" data-doc-id="${Number(d.id)}">Inspect Chunks</button>
            <button class="btn btn-sm btn-secondary" data-action="summarize" data-doc-id="${Number(d.id)}">Summarize</button>
            <button class="btn btn-sm btn-ghost" data-action="delete" data-doc-id="${Number(d.id)}" style="color:var(--accent-rose);">Delete</button>
          </div>
        </div>
      `;
    }).join('');
  } catch (e) {
    console.error('Library load error:', e);
  }
}

$('#libraryCategoryFilter')?.addEventListener('change', loadLibrary);

// ─── Document Inspection ─────────────────────────────────────────────────────

let inspectedDocumentId = null;
let documentEdit = null;
let inspectionSequence = 0;
async function inspectDocument(docId) {
  const sequence = ++inspectionSequence;
  documentEdit = null;
  $('#documentEditForm').hidden = true;
  $('#editDocumentBtn').hidden = true;
  try {
    const doc = await apiFetch(`/documents/${docId}`);
    if (sequence !== inspectionSequence) return;
    inspectedDocumentId = doc.id;
    $('#editDocumentBtn').hidden = !doc.editing_enabled;
    $('#chunksModalTitle').textContent = doc.title;
    $('#chunksModalSubtitle').textContent = `${doc.chunk_count || doc.chunks.length} chunks · ${doc.word_count.toLocaleString()} words · ${doc.file_type.toUpperCase()}`;

    const container = $('#chunksListContainer');
    container.innerHTML = doc.chunks.map(c => `
      <div class="chunk-item">
        <div class="chunk-item-header">
          <span>Chunk #${c.chunk_index} · Page ${c.page_number}</span>
          <span>${c.char_count} chars</span>
        </div>
        <div class="chunk-item-content">${escapeHTML(c.content)}</div>
      </div>
    `).join('');

    openModal('chunksModal');
  } catch (e) {
    console.error('Inspect error:', e);
  }
}

$('#editDocumentBtn').addEventListener('click', async () => {
  const sequence = inspectionSequence;
  const id = inspectedDocumentId;
  try {
    const doc = await apiFetch(`/documents/${id}/edit`);
    if (sequence !== inspectionSequence) return;
    documentEdit = doc;
    $('#editDocTitle').value = doc.title;
    $('#editDocCategory').value = doc.category || 'General';
    $('#editDocTags').value = doc.tags || '';
    $('#editNoteContent').value = doc.content || '';
    $('#editNoteField').hidden = !doc.can_edit_content;
    $('#replaceFileField').hidden = doc.file_type === 'note';
    $('#replaceFileInput').value = '';
    $('#documentEditHint').textContent = doc.can_edit_content ?
      'Changing content may invalidate previous citations and remove cards whose answers no longer exist.' :
      (doc.file_type === 'note' ? 'This older note cannot be reconstructed safely; only metadata can be edited.' : 'Edit metadata here or replace the original file separately.');
    $('#documentEditStatus').textContent = '';
    $('#documentEditForm').hidden = false;
    $('#editDocumentBtn').hidden = true;
    $('#editDocTitle').focus();
  } catch {}
});
$('#cancelDocumentEdit').addEventListener('click', () => {
  documentEdit = null;
  $('#documentEditForm').hidden = true;
  $('#editDocumentBtn').hidden = false;
});
let maxUploadBytes = 25 * 1024 * 1024;
$('#replaceFileBtn').addEventListener('click', async () => {
  const current = documentEdit;
  const file = $('#replaceFileInput').files[0];
  if (!current || !file) { showToast('Select a replacement file.', 'error'); return; }
  if (file.size > maxUploadBytes) { showToast('File exceeds the upload limit.', 'error'); return; }
  if (!confirm('Replace this original file? Changed citations and flashcards may become unavailable. Unsaved metadata edits are not applied.')) return;
  const data = new FormData();
  data.append('file', file); data.append('revision', String(current.revision));
  const replace = $('#replaceFileBtn');
  const save = $('#saveDocumentEdit');
  replace.disabled = true; save.disabled = true;
  try {
    const result = await apiFetch(`/documents/${current.id}/replace`, {method:'POST',body:data});
    if (documentEdit === current) {
      await inspectDocument(current.id);
      showToast(result.original_cleanup_pending ? 'File replaced. Older stored file requires operator cleanup.' : 'File replaced');
    }
    loadLibrary();loadDashboard();
  } catch {
    if (documentEdit === current) $('#documentEditStatus').textContent = 'Could not replace file. Reopen the document if it has changed.';
  } finally { replace.disabled = false; save.disabled = false; }
});
$('#documentEditForm').addEventListener('submit', async event => {
  event.preventDefault();
  const current = documentEdit;
  if (!current) return;
  const payload = {revision: current.revision,title: $('#editDocTitle').value,
    category: $('#editDocCategory').value,tags: $('#editDocTags').value};
  if (current.can_edit_content && $('#editNoteContent').value !== current.content) payload.content = $('#editNoteContent').value;
  const button = $('#saveDocumentEdit');
  button.disabled = true;
  $('#replaceFileBtn').disabled = true;
  try {
    await apiFetch(`/documents/${current.id}/edit`, {method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    if (documentEdit === current) {
      await inspectDocument(current.id);
      showToast('Document updated');
    }
    loadLibrary();
    loadDashboard();
  } catch {
    if (documentEdit === current) $('#documentEditStatus').textContent = 'Could not save. Reopen the document if it has changed.';
  } finally { button.disabled = false; $('#replaceFileBtn').disabled = false; }
});

async function summarizeDocument(docId) {
  try {
    showToast('Generating summary...', 'success');
    const data = await apiFetch(`/documents/${docId}/summarize`, { method: 'POST' });
    $('#summaryModalTitle').textContent = `Summary: ${data.title}`;
    $('#summaryModalBody').innerHTML = `
      <div class="summary-overview">${escapeHTML(data.summary)}</div>
      <h4 style="color:var(--primary);margin-bottom:0.75rem;font-family:var(--font-heading);">Key Takeaways</h4>
      <ul class="summary-takeaways">
        ${data.key_points.map(p => `<li>${escapeHTML(p)}</li>`).join('')}
      </ul>
    `;
    openModal('summaryModal');
  } catch (e) {
    console.error('Summarize error:', e);
  }
}

async function deleteDocument(docId) {
  if (!confirm('Are you sure you want to delete this document and all its chunks? This cannot be undone.')) return;
  try {
    await apiFetch(`/documents/${docId}`, { method: 'DELETE' });
    showToast('Document deleted successfully');
    loadLibrary();
    loadDashboard();
  } catch (e) {
    console.error('Delete error:', e);
  }
}

// ─── Upload Document ─────────────────────────────────────────────────────────

let selectedFile = null;

$('#openUploadBtn')?.addEventListener('click', () => openModal('uploadModal'));
$('#heroUploadBtn')?.addEventListener('click', () => openModal('uploadModal'));
$('#closeUploadModalBtn')?.addEventListener('click', () => closeModal('uploadModal'));
$('#cancelUploadBtn')?.addEventListener('click', () => closeModal('uploadModal'));

const dropZone = $('#fileDropZone');
const fileInput = $('#fileInput');

dropZone?.addEventListener('click', () => fileInput.click());
dropZone?.addEventListener('dragover', (e) => { e.preventDefault(); dropZone.classList.add('dragover'); });
dropZone?.addEventListener('dragleave', () => dropZone.classList.remove('dragover'));
dropZone?.addEventListener('drop', (e) => {
  e.preventDefault();
  dropZone.classList.remove('dragover');
  if (e.dataTransfer.files.length > 0) {
    selectedFile = e.dataTransfer.files[0];
    showSelectedFile();
  }
});
fileInput?.addEventListener('change', () => {
  if (fileInput.files.length > 0) {
    selectedFile = fileInput.files[0];
    showSelectedFile();
  }
});

function showSelectedFile() {
  const badge = $('#selectedFileBadge');
  badge.style.display = 'inline-block';
  badge.textContent = `✓ ${selectedFile.name} (${(selectedFile.size / 1024).toFixed(1)} KB)`;
}

$('#uploadForm')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!selectedFile) {
    showToast('Please select a file first.', 'error');
    return;
  }
  if (selectedFile.size > maxUploadBytes) { showToast('File exceeds the upload limit.', 'error'); return; }
  const formData = new FormData();
  formData.append('file', selectedFile);
  formData.append('title', $('#uploadTitle').value || '');
  formData.append('category', $('#uploadCategory').value || 'General');
  formData.append('tags', $('#uploadTags').value || '');

  const btn = $('#submitUploadBtn');
  btn.querySelector('.btn-text').textContent = 'Processing...';
  btn.disabled = true;

  try {
    const doc = await apiFetch('/documents/upload', { method: 'POST', body: formData });
    showToast(`✓ "${doc.title}" processed: ${doc.chunk_count} chunks indexed!`);
    closeModal('uploadModal');
    selectedFile = null;
    $('#selectedFileBadge').style.display = 'none';
    $('#uploadForm').reset();
    loadDashboard();
  } catch (err) {
    // toast already shown
  } finally {
    btn.querySelector('.btn-text').textContent = 'Process & Ingest';
    btn.disabled = false;
  }
});

// ─── Add Note ────────────────────────────────────────────────────────────────

$('#openAddNoteBtn')?.addEventListener('click', () => openModal('addNoteModal'));
$('#closeAddNoteModalBtn')?.addEventListener('click', () => closeModal('addNoteModal'));
$('#cancelAddNoteBtn')?.addEventListener('click', () => closeModal('addNoteModal'));

$('#addNoteForm')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const title = $('#noteTitle').value.trim();
  const content = $('#noteContent').value.trim();
  if (!title || !content) {
    showToast('Title and content are required.', 'error');
    return;
  }

  try {
    const doc = await apiFetch('/documents/notes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title,
        content,
        category: $('#noteCategory').value || 'General',
        tags: $('#noteTags').value || ''
      })
    });
    showToast(`✓ Note "${doc.title}" saved with ${doc.chunk_count} chunks!`);
    closeModal('addNoteModal');
    $('#addNoteForm').reset();
    loadDashboard();
  } catch (err) {
    // toast already shown
  }
});

// ─── Search ──────────────────────────────────────────────────────────────────

async function executeSearch(query) {
  if (!query || !query.trim()) return;
  const mode = document.querySelector('input[name="searchMode"]:checked')?.value || 'hybrid';
  const cat = $('#searchCategorySelect')?.value || 'All';
  const catParam = cat && cat !== 'All' ? `&category=${encodeURIComponent(cat)}` : '';

  try {
    const data = await apiFetch(`/search?q=${encodeURIComponent(query.trim())}&mode=${mode}&top_k=8${catParam}`);
    
    $('#searchResultsCount').textContent = `Found ${data.total_results} result(s) for "${data.query}"`;
    const list = $('#searchResultsList');

    if (data.results.length === 0) {
      list.innerHTML = '<div class="empty-state">No results found. Try different keywords or a broader search.</div>';
      return;
    }

    list.innerHTML = data.results.map(r => {
      const scoreClass = r.score >= 0.5 ? 'score-high' : 'score-med';
      return `
        <div class="result-card">
          <div class="result-header">
            <div class="result-title-group">
              <span class="result-title">${escapeHTML(r.document_title)}</span>
              <span class="score-badge ${scoreClass}">${(r.score * 100).toFixed(0)}% match</span>
            </div>
            <span class="category-pill">${escapeHTML(r.category)}</span>
          </div>
          <div class="result-snippet">${escapeHTML(r.snippet)}</div>
          <div class="result-footer">
            <span>Page ${r.page_number} · Chunk #${r.chunk_index}</span>
            <span>Lexical: ${(r.lexical_score * 100).toFixed(0)}% · Semantic: ${(r.semantic_score * 100).toFixed(0)}%</span>
          </div>
        </div>
      `;
    }).join('');
  } catch (e) {
    console.error('Search error:', e);
  }
}

$('#executeSearchBtn')?.addEventListener('click', () => executeSearch($('#searchPaneInput').value));
$('#searchPaneInput')?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') executeSearch($('#searchPaneInput').value);
});

// Global quick search
$('#globalSearchInput')?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    const q = e.target.value.trim();
    if (q) {
      switchTab('search');
      $('#searchPaneInput').value = q;
      executeSearch(q);
    }
  }
});

// ─── AI Chat (RAG) ──────────────────────────────────────────────────────────

let sendingQuestion = false;
let loadingHistory = null;
let historyLoaded = false;

async function sendQuestion(text) {
  if (!text || !text.trim() || sendingQuestion) return;
  sendingQuestion = true;
  await loadChatHistory();
  if (!historyLoaded) {
    sendingQuestion = false;
    showToast('Could not load chat history. Please try again.');
    return;
  }
  const question = text.trim();

  // Add user message to UI
  appendChatMessage('user', question);
  $('#chatInput').value = '';

  // Show typing indicator
  const typingId = appendTypingIndicator();

  try {
    const data = await apiFetch('/questions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, top_k: 4 })
    });

    removeTypingIndicator(typingId);
    appendChatMessage('assistant', data.answer, data.sources, data.model_used, data.confidence, data.id, data.source_verification_enabled, data.feedback_enabled, data.feedback);

    // Update engine tag
    $('#chatEngineTag').textContent = `Model: ${data.model_used} (RAG)`;
  } catch (e) {
    removeTypingIndicator(typingId);
    appendChatMessage('assistant', 'An error occurred while processing your question. Please try again.', [], 'Error', 0);
  } finally {
    sendingQuestion = false;
  }
}

function appendChatMessage(role, text, sources = [], model = '', confidence = 0, questionId = null, verify = false, feedbackEnabled = false, feedback = null) {
  const container = $('#chatMessagesContainer');
  const row = document.createElement('div');
  row.className = `message-row message-${role}`;

  const avatar = document.createElement('div');
  avatar.className = `message-avatar ${role === 'user' ? 'user-avatar' : 'bot-avatar'}`;
  avatar.textContent = role === 'user' ? 'You' : 'AI';

  const bubble = document.createElement('div');
  bubble.className = 'message-bubble';

  if (role === 'user') {
    bubble.textContent = text;
  } else {
    bubble.innerHTML = renderMarkdown(text);
    const canVerify = verify && Number.isSafeInteger(questionId) && questionId > 0;
    if (canVerify) linkSourceMarkers(bubble, sources, questionId);

    // Sources
    if (sources && sources.length > 0) {
      const srcBox = document.createElement('div');
      srcBox.className = 'sources-box';
      const heading = document.createElement('div');
      heading.className = 'sources-title';
      heading.textContent = 'Cited excerpts';
      srcBox.appendChild(heading);
      for (const source of sources) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'source-tag-item';
        button.textContent = `📄 ${source.document_title} · P${source.page_number} · ${(source.score * 100).toFixed(0)}% relevance`;
        button.title = truncate(source.snippet, 200);
        if (canVerify) {
          configureCitation(button, questionId, source.chunk_id);
        } else {
          button.dataset.action = 'inspect';
          button.dataset.docId = String(source.document_id);
        }
        srcBox.appendChild(button);
      }
      bubble.appendChild(srcBox);
    }
    if (feedbackEnabled && Number.isSafeInteger(questionId) && questionId > 0) {
      bubble.appendChild(answerFeedbackPanel(questionId, feedback));
    }
  }

  row.appendChild(avatar);
  row.appendChild(bubble);
  container.appendChild(row);
  container.scrollTop = container.scrollHeight;
}

function answerFeedbackPanel(questionId, initialRating) {
  const ratings = [
    ['helpful', 'Helpful'], ['incorrect', 'Incorrect'], ['incomplete', 'Incomplete'],
    ['irrelevant', 'Irrelevant'], ['incorrect_citation', 'Incorrect citation']
  ];
  const panel = document.createElement('div');
  panel.className = 'answer-feedback';
  const label = document.createElement('label');
  label.textContent = 'Rate this answer';
  const select = document.createElement('select');
  select.className = 'select-input';
  select.setAttribute('aria-label', 'Rate this answer');
  for (const [value, text] of [['', 'Choose feedback'], ...ratings]) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = text;
    select.appendChild(option);
  }
  label.appendChild(select);
  const save = document.createElement('button');
  save.type = 'button';
  save.className = 'btn btn-sm btn-secondary';
  save.textContent = 'Save feedback';
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'btn btn-sm btn-ghost';
  remove.textContent = 'Remove feedback';
  const status = document.createElement('span');
  status.className = 'feedback-status';
  status.setAttribute('role', 'status');
  let saved = ratings.some(([value]) => value === initialRating) ? initialRating : '';
  let busy = false;
  select.value = saved;
  status.textContent = saved ? 'Feedback saved' : '';
  function sync() {
    select.disabled = busy;
    save.disabled = busy || !select.value || select.value === saved;
    remove.disabled = busy || !saved;
  }
  select.addEventListener('change', () => {
    status.textContent = select.value === saved ? (saved ? 'Feedback saved' : '') : 'Unsaved selection';
    sync();
  });
  async function submit(withdraw) {
    if (busy) return;
    busy = true;
    sync();
    try {
      const result = await apiFetch(`/questions/${questionId}/feedback`, withdraw ? { method: 'DELETE' } :
        { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rating: select.value }) });
      saved = result.rating || '';
      select.value = saved;
      status.textContent = withdraw ? 'Feedback removed' : 'Feedback saved';
    } catch {
      status.textContent = 'Could not update feedback. Try again.';
    } finally {
      busy = false;
      sync();
    }
  }
  save.addEventListener('click', () => submit(false));
  remove.addEventListener('click', () => submit(true));
  panel.append(label, save, remove, status);
  sync();
  return panel;
}

function configureCitation(button, questionId, chunkId) {
  button.dataset.action = 'verify-source';
  button.dataset.questionId = String(questionId);
  button.dataset.chunkId = String(chunkId);
}

function linkSourceMarkers(bubble, sources, questionId) {
  const allowed = new Set(sources.map(s => s.chunk_id));
  // Only trailing markers on rendered evidence list items, never arbitrary HTML.
  for (const li of bubble.querySelectorAll('li')) {
    const last = li.lastChild;
    if (!last || last.nodeType !== 3) continue;
    const match = last.textContent.match(/\[Source (\d+)\]$/);
    if (!match) continue;
    const chunkId = Number(match[1]);
    if (!Number.isSafeInteger(chunkId) || chunkId < 1) continue;
    last.textContent = last.textContent.slice(0, -match[0].length);
    const available = allowed.has(chunkId);
    const label = document.createElement(available ? 'button' : 'span');
    label.textContent = available ? match[0] : `[Source ${chunkId} unavailable]`;
    label.className = available ? 'inline-source-button' : 'source-unavailable';
    if (available) {
      label.type = 'button';
      configureCitation(label, questionId, chunkId);
    }
    li.appendChild(label);
  }
}

let sourceRequestSequence = 0;
async function inspectSource(questionId, chunkId) {
  if (!Number.isSafeInteger(questionId) || !Number.isSafeInteger(chunkId) || questionId < 1 || chunkId < 1) return;
  const sequence = ++sourceRequestSequence;
  const dialog = $('#sourceDialog');
  const title = $('#sourceDialogTitle');
  const meta = $('#sourceDialogMeta');
  const content = $('#sourceDialogContent');
  title.textContent = 'Cited excerpt';
  meta.textContent = '';
  content.textContent = 'Checking the saved citation…';
  if (!dialog.open) dialog.showModal();
  try {
    const proof = await apiFetch(`/questions/${questionId}/sources/${chunkId}`);
    if (sequence !== sourceRequestSequence || !dialog.open) return;
    title.textContent = proof.document_title;
    meta.textContent = `Source ${proof.chunk_id} · Page ${proof.page_number} · Chunk ${proof.chunk_index + 1}`;
    content.replaceChildren();
    for (const passage of proof.passages) {
      const context = document.createElement('p');
      context.className = 'evidence-context';
      context.append(document.createTextNode((passage.before_truncated ? '…' : '') + passage.before));
      const mark = document.createElement('mark');
      mark.textContent = passage.quote;
      context.append(mark, document.createTextNode(passage.after + (passage.after_truncated ? '…' : '')));
      content.appendChild(context);
    }
  } catch {
    if (sequence === sourceRequestSequence && dialog.open) {
      content.textContent = 'Cited source unavailable. The document or saved citation may have changed or been removed.';
    }
  }
}

$('#closeSourceDialogBtn')?.addEventListener('click', () => $('#sourceDialog').close());
$('#sourceDialog')?.addEventListener('close', () => {
  // A late response cannot repopulate a closed dialog.
  if (!$('#sourceDialog').open) {
    ++sourceRequestSequence;
    $('#sourceDialogContent').replaceChildren();
  }
});

let typingCounter = 0;
function appendTypingIndicator() {
  const container = $('#chatMessagesContainer');
  const id = `typing-${++typingCounter}`;
  const row = document.createElement('div');
  row.className = 'message-row message-assistant';
  row.id = id;
  row.innerHTML = `
    <div class="message-avatar bot-avatar">AI</div>
    <div class="message-bubble" style="opacity:0.6;">
      <em>Searching knowledge base and generating answer...</em>
    </div>
  `;
  container.appendChild(row);
  container.scrollTop = container.scrollHeight;
  return id;
}

function removeTypingIndicator(id) {
  const el = document.getElementById(id);
  if (el) el.remove();
}

$('#sendQuestionBtn')?.addEventListener('click', () => sendQuestion($('#chatInput').value));
$('#chatInput')?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendQuestion($('#chatInput').value);
  }
});

// Suggested prompt chips
$$('.prompt-chip').forEach(chip => {
  chip.addEventListener('click', () => {
    const prompt = chip.dataset.prompt;
    $('#chatInput').value = prompt;
    sendQuestion(prompt);
  });
});

// Hero Ask AI button
$('#heroAskAiBtn')?.addEventListener('click', () => switchTab('chat'));

// View all buttons on dashboard
$('#viewAllDocsBtn')?.addEventListener('click', () => switchTab('library'));
$('#viewAllQuestionsBtn')?.addEventListener('click', () => switchTab('chat'));

// Chat history
async function loadChatHistory() {
  if (historyLoaded) return;
  if (!loadingHistory) {
    loadingHistory = (async () => {
      try {
        const history = await apiFetch('/questions?limit=30');
        for (const entry of history.slice().reverse()) {
          appendChatMessage('user', entry.question);
          appendChatMessage('assistant', entry.answer, entry.sources, entry.model_used, 0, entry.id, entry.source_verification_enabled, entry.feedback_enabled, entry.feedback);
        }
        if (!history.length) {
          appendChatMessage('assistant', 'Ask a question about your uploaded study materials. I will cite relevant excerpts or tell you when evidence is insufficient.');
        }
        historyLoaded = true;
      } catch (e) {
        showToast('Could not load chat history.');
      } finally {
        loadingHistory = null;
      }
    })();
  }
  return loadingHistory;
}

$('#clearChatHistoryBtn')?.addEventListener('click', async () => {
  if (sendingQuestion || loadingHistory || !confirm('Clear all question history? This cannot be undone.')) return;
  sendingQuestion = true;
  try {
    await apiFetch('/questions', { method: 'DELETE' });
    $('#chatMessagesContainer').innerHTML = '';
    showToast('Chat history cleared');
    historyLoaded = false;
    await loadChatHistory();
  } catch (e) {
    showToast('Could not clear chat history.');
  } finally {
    sendingQuestion = false;
  }
});

// ─── Flashcards ──────────────────────────────────────────────────────────────

async function populateFlashcardDocSelect() {
  try {
    const docs = await apiFetch('/documents');
    const sel = $('#flashcardDocSelect');
    const previous = sel.value;
    sel.innerHTML = '<option value="">Choose a document...</option>' +
      docs.map(d => `<option value="${Number(d.id)}">${escapeHTML(d.title)}</option>`).join('');
    if (docs.some(d => String(d.id) === previous)) sel.value = previous;
    const settings = await apiFetch('/settings');
    $('#reviewPanel').hidden = !settings.spaced_repetition_enabled;
    $('#reviewGenerateBtn').hidden = !settings.spaced_repetition_enabled;
    if (settings.spaced_repetition_enabled) await refreshReviewOverview();
  } catch (e) {
    console.error('Flashcard select error:', e);
  }
}

$('#loadFlashcardsBtn')?.addEventListener('click', async () => {
  const docId = $('#flashcardDocSelect').value;
  if (!docId) {
    showToast('Please select a document first.', 'error');
    return;
  }

  try {
    showToast('Generating flashcards...');
    const data = await apiFetch(`/documents/${docId}/flashcards`, { method: 'POST' });
    const stage = $('#flashcardsStage');

    if (!data.flashcards || data.flashcards.length === 0) {
      stage.innerHTML = '<div class="empty-state">No flashcards could be generated from this document. Try a document with more structured content.</div>';
      return;
    }

    let currentIdx = 0;
    const cards = data.flashcards;

    function renderCard(idx) {
      const card = cards[idx];
      stage.innerHTML = `
        <div class="flashcard-viewport">
          <div class="flashcard-inner" id="flashcardInner">
            <div class="flashcard-face flashcard-front">
              <span class="flashcard-label">Question ${idx + 1} of ${cards.length}</span>
              <div class="flashcard-text">${escapeHTML(card.question)}</div>
              <span class="flashcard-hint">Click to reveal answer</span>
            </div>
            <div class="flashcard-face flashcard-back">
              <span class="flashcard-label">Answer</span>
              <div class="flashcard-text">${escapeHTML(card.answer)}</div>
              <span class="flashcard-hint">${escapeHTML(card.hint || '')}</span>
            </div>
          </div>
        </div>
        <div class="flashcard-controls">
          <button class="btn btn-secondary" id="fcPrev" ${idx === 0 ? 'disabled' : ''}>← Previous</button>
          <span style="color:var(--text-sub);font-size:0.85rem;">${idx + 1} / ${cards.length}</span>
          <button class="btn btn-primary" id="fcNext" ${idx === cards.length - 1 ? 'disabled' : ''}>Next →</button>
        </div>
      `;

      $('#flashcardInner')?.addEventListener('click', () => {
        $('#flashcardInner').classList.toggle('flipped');
      });
      $('#fcPrev')?.addEventListener('click', () => { if (idx > 0) renderCard(idx - 1); });
      $('#fcNext')?.addEventListener('click', () => { if (idx < cards.length - 1) renderCard(idx + 1); });
    }

    renderCard(0);
    showToast(`${cards.length} flashcards generated!`);
  } catch (e) {
    console.error('Flashcard error:', e);
  }
});

// ─── Persistent review deck ──────────────────────────────────────────────────
let reviewBusy = false;
let reviewQueue = [];
let reviewIndex = 0;
let overviewSequence = 0;

function reviewText(tag, text, className = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function setReviewBusy(value) {
  reviewBusy = value;
  $('#reviewGenerateBtn').disabled = value;
  $('#reviewDueBtn').disabled = value;
}

async function refreshReviewOverview() {
  const sequence = ++overviewSequence;
  try {
    const progress = await apiFetch('/reviews/overview');
    if (overviewSequence !== sequence) return;
    $('#reviewOverview').textContent = `${progress.total} saved · ${progress.due} due · ${progress.reviewed} reviewed · ${progress.reviewed_today} reviewed today (UTC) · ${progress.difficult} need practice`;
    const subjects = $('#reviewSubjects');
    subjects.replaceChildren();
    if (progress.subjects.length) {
      subjects.appendChild(reviewText('h4', 'Progress by subject'));
      for (const subject of progress.subjects) {
        const row = reviewText('div', '', 'review-subject');
        row.append(reviewText('strong', subject.category),
          reviewText('span', `${subject.reviewed}/${subject.total} reviewed · ${subject.due} due · ${subject.difficult} need practice`));
        subjects.appendChild(row);
      }
      if (progress.subject_count > progress.subjects.length) {
        subjects.appendChild(reviewText('p', `Showing ${progress.subjects.length} of ${progress.subject_count} subjects.`));
      }
    }
  } catch {
    if (overviewSequence === sequence) $('#reviewOverview').textContent = 'Could not load review progress.';
  }
}

$('#reviewGenerateBtn')?.addEventListener('click', async () => {
  const id = Number($('#flashcardDocSelect').value);
  if (!Number.isSafeInteger(id) || id < 1) {
    showToast('Select a document to add to your review deck.', 'error');
    return;
  }
  if (reviewBusy) return;
  setReviewBusy(true);
  const notice = $('#reviewNotice');
  notice.textContent = 'Preparing review cards…';
  try {
    const result = await apiFetch(`/reviews/documents/${id}`, { method: 'POST' });
    notice.textContent = result.total === 0 ? 'No supported definitions found in this document.' :
      `${result.created} new cards added; ${result.total} saved from this document. Existing schedules are unchanged.`;
    await refreshReviewOverview();
  } catch {
    notice.textContent = 'Could not add review cards. Try again.';
  } finally {
    setReviewBusy(false);
  }
});

$('#reviewDueBtn')?.addEventListener('click', async () => {
  if (reviewBusy) return;
  setReviewBusy(true);
  const stage = $('#reviewSession');
  stage.textContent = 'Loading due cards…';
  try {
    const result = await apiFetch('/reviews/due?limit=20');
    reviewQueue = result.cards;
    reviewIndex = 0;
    renderReviewCard();
    await refreshReviewOverview();
  } catch {
    stage.textContent = 'Could not load due cards. Try again.';
  } finally {
    setReviewBusy(false);
  }
});

function renderReviewCard() {
  const stage = $('#reviewSession');
  stage.replaceChildren();
  if (!reviewQueue.length) {
    stage.textContent = 'No cards are due. Add a document or check back after the next scheduled review.';
    return;
  }
  if (reviewIndex >= reviewQueue.length) {
    stage.textContent = 'Review session complete. Check for more due cards whenever you are ready.';
    return;
  }
  const card = reviewQueue[reviewIndex];
  const progress = reviewText('p', `Card ${reviewIndex + 1} of ${reviewQueue.length} · ${card.document_title} · Page ${card.page_number}`, 'review-card-meta');
  const prompt = reviewText('h3', card.question, 'review-question');
  const reveal = reviewText('button', 'Reveal answer', 'btn btn-primary');
  reveal.type = 'button';
  const status = reviewText('p', '', 'review-notice');
  status.setAttribute('role', 'status');
  stage.append(progress, prompt, reveal, status);
  reveal.addEventListener('click', async () => {
    if (reviewBusy) return;
    reveal.disabled = true;
    setReviewBusy(true);
    try {
      const detail = await apiFetch(`/reviews/cards/${card.id}`);
      if (detail.revision !== card.revision) {
        status.textContent = 'This card has changed. Refresh the due queue.';
        return;
      }
      reveal.remove();
      stage.insertBefore(reviewText('p', detail.answer, 'review-answer'), status);
      const source = document.createElement('details');
      source.className = 'review-source';
      source.appendChild(reviewText('summary', 'Show source context'));
      source.appendChild(reviewText('p', `${detail.source.document_title} · Page ${detail.source.page_number} · Chunk ${detail.source.chunk_index + 1}`, 'review-card-meta'));
      for (const passage of detail.source.passages) {
        const context = reviewText('p', '', 'evidence-context');
        context.append(document.createTextNode((passage.before_truncated ? '…' : '') + passage.before),
                       reviewText('mark', passage.quote),
                       document.createTextNode(passage.after + (passage.after_truncated ? '…' : '')));
        source.appendChild(context);
      }
      stage.insertBefore(source, status);
      stage.insertBefore(reviewText('p', 'How well did you recall the answer?', 'review-card-meta'), status);
      const grades = reviewText('div', '', 'review-grades');
      for (const [rating, label] of [['again','Again'],['hard','Hard'],['good','Good'],['easy','Easy']]) {
        const button = reviewText('button', label, 'btn ' + (rating === 'good' ? 'btn-primary' : 'btn-secondary'));
        button.type = 'button';
        button.addEventListener('click', async () => {
          if (reviewBusy) return;
          setReviewBusy(true);
          for (const child of grades.children) child.disabled = true;
          try {
            const result = await apiFetch(`/reviews/cards/${card.id}/grade`, {
              method: 'POST', headers: {'Content-Type': 'application/json'},
              body: JSON.stringify({ rating, revision: card.revision })
            });
            $('#reviewNotice').textContent = `Next review: ${new Date(result.due_at * 1000).toLocaleString()}.`;
            reviewIndex++;
            renderReviewCard();
            await refreshReviewOverview();
          } catch {
            status.textContent = 'Could not record this grade. Refresh the due queue if the card changed.';
            for (const child of grades.children) child.disabled = false;
          } finally {
            setReviewBusy(false);
          }
        });
        grades.appendChild(button);
      }
      stage.insertBefore(grades, status);
    } catch {
      status.textContent = 'Card or source unavailable. Refresh the due queue.';
    } finally {
      setReviewBusy(false);
      if (reveal.isConnected) reveal.disabled = false;
    }
  });
}

// ─── Settings Modal ──────────────────────────────────────────────────────────

$('#openSettingsBtn')?.addEventListener('click', async () => {
  openModal('settingsModal');
  try {
    const settings = await apiFetch('/settings');
    $('#geminiStatusHint').textContent = `Status: ${settings.gemini_api_key_configured ? 'Enabled by server' : 'Not configured'}`;
    $('#openaiStatusHint').textContent = `Status: ${settings.openai_api_key_configured ? 'Enabled by server' : 'Not configured'}`;
    $('#settingProvider').value = settings.default_provider || 'local_simulated';
  } catch (e) {
    console.error('Settings load error:', e);
  }
});
$('#closeSettingsModalBtn')?.addEventListener('click', () => closeModal('settingsModal'));
$('#cancelSettingsBtn')?.addEventListener('click', () => closeModal('settingsModal'));

$('#settingsForm')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const payload = {};
  payload.default_provider = $('#settingProvider').value;

  try {
    await apiFetch('/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    showToast('Settings saved successfully!');
    closeModal('settingsModal');
  } catch (e) {
    console.error('Settings save error:', e);
  }
});

// ─── Modal Close Handlers ────────────────────────────────────────────────────

$('#closeChunksModalBtn')?.addEventListener('click', () => closeModal('chunksModal'));
$('#closeSummaryModalBtn')?.addEventListener('click', () => closeModal('summaryModal'));

// Close modals on overlay click
$$('.modal-overlay').forEach(overlay => {
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) overlay.classList.remove('active');
  });
});

document.addEventListener('click', (event) => {
  const el = event.target.closest('[data-action]');
  if (!el || !signedIn) return;
  const id = Number(el.dataset.docId);
  if (el.dataset.action === 'chat') { switchTab('chat'); return; }
  if (el.dataset.action === 'verify-source') {
    inspectSource(Number(el.dataset.questionId), Number(el.dataset.chunkId));
    return;
  }
  if (!Number.isSafeInteger(id) || id < 1) return;
  if (el.dataset.action === 'inspect') inspectDocument(id);
  if (el.dataset.action === 'summarize') summarizeDocument(id);
  if (el.dataset.action === 'delete') deleteDocument(id);
});

let registerMode = false;
function showAccount(user) {
  signedIn = true;
  $('#accountScreen').hidden = true;
  $('.app-container').hidden = false;
  $('#accountName').textContent = user.username;
  loadDashboard();
}
async function initializeAccount() {
  try {
    const config = await fetch(API + '/auth/config', { credentials:'same-origin' });
    if (config.ok) {
      const settings = await config.json();
      $('#toggleAccountMode').hidden = !settings.registration_enabled;
      if (Number.isInteger(settings.max_upload_bytes) && settings.max_upload_bytes > 0 && settings.max_upload_bytes <= maxUploadBytes) {
        maxUploadBytes = settings.max_upload_bytes;
        $('#uploadLimit').textContent = 'Supported formats: PDF, Plain Text (.txt), Markdown (.md) (Max: ' + (maxUploadBytes / 1000000) + ' MB)';
      }
    }
    const response = await fetch(API + '/auth/me', { credentials:'same-origin' });
    if (response.ok) showAccount(await response.json());
    else {
      $('#accountScreen').hidden = false;
    }
  } catch {
    $('#accountScreen').hidden = false;
    $('#accountError').textContent = 'Unable to reach StudyAI. Try again.';
  }
}
$('#toggleAccountMode').addEventListener('click', () => {
  registerMode = !registerMode;
  $('#accountTitle').textContent = registerMode ? 'Create your account' : 'Sign in';
  $('#accountSubmit').textContent = registerMode ? 'Create account' : 'Sign in';
  $('#toggleAccountMode').textContent = registerMode ? 'Already have an account? Sign in' : 'New here? Create an account';
  $('#accountPassword').autocomplete = registerMode ? 'new-password' : 'current-password';
  $('#accountPassword').minLength = registerMode ? 12 : 1;
  $('#accountError').textContent = '';
});
$('#accountForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = $('#accountSubmit');
  button.disabled = true;
  $('#accountError').textContent = '';
  try {
    const user = await apiFetch(registerMode ? '/auth/register' : '/auth/login', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({username:$('#accountUsername').value, password:$('#accountPassword').value})
    });
    $('#accountForm').reset();
    showAccount(user);
  } catch (e) {
    $('#accountError').textContent = e.message;
  } finally {
    button.disabled = false;
    $('#accountPassword').value = '';
  }
});
$('#logoutBtn').addEventListener('click', async () => {
  try {
    await apiFetch('/auth/logout', {method:'POST'});
    location.reload();
  } catch {}
});

// ─── Init ────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', initializeAccount);
