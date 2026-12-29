// Draws one compare_book_sources result as a table: a row per fact, a column
// per source, and the marker on the answer the catalogue kept.
//
// Everything is set with textContent. The values come from other people's
// databases, and Google Books sends HTML in some of its fields.

const SOURCES = {
  openlibrary: 'Open Library',
  googlebooks: 'Google Books',
  gutendex: 'Project Gutenberg',
};

const FACTS = {
  title: 'Title',
  published_year: 'Year',
  publisher: 'Publisher',
  page_count: 'Pages',
};

const VERDICTS = {
  agree: 'They agree',
  conflict: 'They conflict',
  different_question: 'Both can be right',
  single_source: 'Only one source',
};

// What a value describes when the source was talking about the work.
const ABOUT_WORK = {
  title: 'the work',
  published_year: 'first published',
  publisher: 'all editions',
  page_count: 'typical edition',
};

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function sentence(facts) {
  const named = (verdict) =>
    facts.filter((fact) => fact.verdict === verdict).map((fact) => FACTS[fact.field].toLowerCase());
  const list = (names) => new Intl.ListFormat('en').format(names);
  const conflicts = named('conflict');
  const scopes = named('different_question');

  if (conflicts.includes('title')) {
    return 'The sources give different titles. One of them may be describing another book.';
  }
  if (conflicts.length) {
    return `The sources answer the same question differently on ${list(conflicts)}. At most one can be right.`;
  }
  if (scopes.length) {
    return `The sources differ on ${list(scopes)}, but they were asked different things: one describes this edition, the other every edition of the work.`;
  }
  if (named('agree').length) return 'The sources agree on everything they both report.';
  return 'Only one source describes this book, so nothing here has been confirmed.';
}

function answer(fact, source) {
  const cell = element('td');
  const said = fact.said[source];
  if (!said) {
    cell.append(element('small', 'Not given'));
    return cell;
  }
  const kept = fact.kept_from?.includes(source);
  cell.append(element(kept ? 'mark' : 'span', said.value));
  const notes = [];
  if (kept) notes.push('kept');
  if (fact.verdict === 'different_question') {
    notes.push(said.about === 'work' ? ABOUT_WORK[fact.field] : 'this edition');
  }
  if (notes.length) cell.append(element('small', notes.join(', ')));
  return cell;
}

export function evidence(result) {
  const { book, facts } = result;
  const sources = Object.keys(SOURCES).filter((source) => result.sources.includes(source));
  const card = element('article', undefined, 'evidence');

  card.append(element('h3', book.title));
  const by = [book.authors?.join(', '), book.isbn13 && `ISBN ${book.isbn13}`].filter(Boolean);
  if (by.length) card.append(element('p', by.join(' · '), 'who'));

  if (!facts.length) {
    card.append(element('p', 'None of the sources shown here describe this book.', 'finding'));
    return card;
  }
  card.append(element('p', sentence(facts), 'finding'));

  const table = element('table');
  const head = element('tr');
  head.append(element('th', 'Fact'), ...sources.map((source) => element('th', SOURCES[source])));
  head.querySelectorAll('th').forEach((cell) => { cell.scope = 'col'; });
  table.append(element('thead'), element('tbody'));
  table.tHead.append(head);

  for (const fact of facts) {
    const row = element('tr');
    const name = element('th', FACTS[fact.field]);
    name.scope = 'row';
    name.append(element('small', VERDICTS[fact.verdict], fact.verdict));
    row.append(name, ...sources.map((source) => answer(fact, source)));
    table.tBodies[0].append(row);
  }
  card.append(table);

  const elsewhere = facts.filter((fact) => fact.kept && !fact.kept_from);
  if (elsewhere.length) {
    const kept = elsewhere.map((fact) => `${FACTS[fact.field].toLowerCase()} “${fact.kept}”`);
    card.append(element('p', `The catalogue kept a value neither column shows: ${kept.join(', ')}.`, 'aside'));
  }
  return card;
}

// Every comparison in one chat turn, or null when there is none to draw.
export function evidenceForTurn(turn) {
  const cards = [];
  for (const { call, result } of turn.tools) {
    if (call.name !== 'compare_book_sources' || typeof result !== 'string') continue;
    let parsed;
    try {
      parsed = JSON.parse(result);
    } catch {
      continue; // A failed call answers in plain text.
    }
    if (parsed.facts) cards.push(evidence(parsed));
  }
  if (!cards.length) return null;
  const holder = element('div');
  holder.append(...cards);
  return holder;
}
