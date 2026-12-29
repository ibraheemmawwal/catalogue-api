import { evidence, evidenceForTurn } from './evidence.js';

// Pinned with its hash: this script runs on the page's own origin, so a new
// release should arrive by a commit here and not by itself.
const CHAT_SCRIPT = 'https://cdn.jsdelivr.net/npm/@tensorpass/aiconnect-elements@0.1.30/dist/aiconnect-elements.js';
const CHAT_INTEGRITY = 'sha384-2+P6TzHBaHBA+cIcpH5zj3y/kTGzgPdmmQPHA91wvGhzfxCe4BZ17VMeI4o/jNnE';

const SYSTEM = `You answer questions about books from this site's catalogue, which records what each source said.

Before stating any fact about a book, call search_books to find it, then compare_book_sources with its id. When several editions share the title, compare one that has two or more sources. For an example of a disagreement, call list_conflicting_books, then compare_book_sources on the best-known book in the list.

Name the source of each fact you give. When a verdict is "conflict", give both answers and say which one the catalogue kept. When it is "different_question", explain that one source described the work and the other this edition, so both can be right; do not call it a disagreement.

The search returns the closest titles even when the book is missing. If none of them is the book that was asked about, say the catalogue does not have it, do not compare another book, and do not answer from memory.

A table of the comparison appears under your answer, so reply in two or three sentences and do not repeat the table.`;

const TOOL_LABELS = {
  search_books: 'Looking for the book',
  compare_book_sources: 'Comparing what each source said',
  list_conflicting_books: 'Finding books with conflicting sources',
};

const SUGGESTIONS = [
  'When was Before I Go to Sleep published?',
  'Who published The Fall of Hyperion?',
  'Show me a book the sources disagree about',
];

async function showExamples() {
  const holder = document.querySelector('#example');
  try {
    const response = await fetch('/page/examples.json');
    if (!response.ok) throw new Error(`examples answered ${response.status}`);
    const { recorded, books } = await response.json();
    const buttons = books.map((result) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = result.book.title;
      button.addEventListener('click', () => {
        buttons.forEach((other) => other.setAttribute('aria-pressed', String(other === button)));
        holder.replaceChildren(evidence(result));
      });
      return button;
    });
    document.querySelector('#example-buttons').replaceChildren(...buttons);
    buttons[0].click();
    const date = new Date(`${recorded}T00:00:00Z`)
      .toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });
    document.querySelector('#example-date').textContent = `Copied from the catalogue on ${date}.`;
  } catch (error) {
    console.error(error);
    holder.textContent = 'The example did not load. Reload the page to try again.';
  }
}

function openChat() {
  const chat = document.createElement('aiconnect-chat');
  const attributes = {
    variant: 'inline',
    mcp: '/mcp/page',
    system: SYSTEM,
    heading: 'Who says?',
    intro: 'Which book?',
    placeholder: 'Ask about a book',
    suggestions: JSON.stringify(SUGGESTIONS),
    'tool-labels': JSON.stringify(TOOL_LABELS),
    'tool-images': 'false',
    'sign-in-callback': '/page/callback.html',
    credit: '',
  };
  const key = document.body.dataset.siteKey;
  if (key) attributes['site-key'] = key;
  for (const [name, value] of Object.entries(attributes)) chat.setAttribute(name, value);
  chat.renderToolResults = evidenceForTurn;

  const place = document.querySelector('#chat');
  const ask = document.querySelector('#ask');
  const status = document.createElement('p');
  status.setAttribute('role', 'status');
  status.textContent = 'Opening the chat…';
  place.replaceChildren(status);

  const script = document.createElement('script');
  script.src = CHAT_SCRIPT;
  script.integrity = CHAT_INTEGRITY;
  script.crossOrigin = 'anonymous';
  script.addEventListener('load', () => {
    ask.querySelector('#open-chat').hidden = true;
    place.replaceChildren(chat);
    chat.tabIndex = -1;
    chat.focus({ preventScroll: true });
    chat.scrollIntoView({ block: 'nearest' });
  });
  script.addEventListener('error', () => {
    script.remove();
    status.textContent = 'The chat did not load. Check your connection, or a blocker that stops cdn.jsdelivr.net, then try again.';
  });
  document.head.append(script);
}

document.querySelector('#open-chat').addEventListener('click', openChat);

// A visitor coming back from the TensorPass app, or from another browser with
// a drafted question, has already opened the chat once.
if (/^#(tensorpass-bind|aiconnect-draft)=/.test(location.hash)) openChat();

showExamples();
