import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import * as adf from '../src/adf';
import type { Ticket } from '../src/contract';

const { TEXT_BUDGET } = adf;

// A document as a test reads it: a plain tree it can walk to any node of. Every part is typed as
// present, and the assertions say what is.
interface Tree {
  type: string;
  version: number;
  text: string;
  marks: unknown;
  content: Tree[];
}

// What the app writes, read as a tree.
const description = (ticket: Ticket) => adf.description(ticket) as unknown as Tree;
const comment = (note: string) => adf.comment(note) as unknown as Tree;
const pointer = (words: string, key: string, address: string) => adf.pointer(words, key, address) as unknown as Tree;
const continuation = (from: adf.Continuation) => adf.continuation(from) as unknown as Tree;

const TICKET: Ticket = {
  title: 'Incident 7001',
  severity: 'High',
  summary: 'A sign-in from an unfamiliar location.\nSeen twice.\n\nSecond paragraph.',
  sourceUrl: 'https://security.microsoft.com/incident2/7001/overview',
  facts: [{ name: 'Incident number', value: '7001' }, { name: 'Tactics', value: '' }, { name: '', value: 'No name' }],
  sections: [{ heading: 'Alerts', lines: ['One', '', 'Two'] }, { heading: 'Nothing here', lines: [] }, { heading: '', lines: ['Loose'] }],
};

// Every piece of text in a document, in order.
function texts(given: unknown): string[] {
  const node = given as Tree;
  if (node.type === 'text') return [node.text];
  return (node.content ?? []).flatMap(texts);
}

// Every node, so a test can ask whether any breaks a rule.
function nodes(node: Tree): Tree[] {
  return [node, ...(node.content ?? []).flatMap(nodes)];
}

describe('the description', () => {
  it('holds the summary, the facts with a value, each section and a link back', () => {
    const document = description(TICKET);
    assert.deepEqual([document.type, document.version], ['doc', 1]);
    assert.deepEqual(
      document.content.map((node) => node.type),
      ['paragraph', 'paragraph', 'bulletList', 'heading', 'bulletList', 'heading', 'bulletList', 'paragraph'],
    );
    assert.deepEqual(texts(document), [
      'A sign-in from an unfamiliar location.',
      'Seen twice.',
      'Second paragraph.',
      'Incident number: ',
      '7001',
      'No name',
      'Alerts',
      'One',
      'Two',
      'Nothing here',
      'Loose',
      'Source: ',
      'https://security.microsoft.com/incident2/7001/overview',
    ]);
  });

  it('keeps a line break inside a paragraph', () => {
    assert.deepEqual(description(TICKET).content[0].content.map((node) => node.type), ['text', 'hardBreak', 'text']);
  });

  it('shows a fact name in bold and links the incident', () => {
    const document = description(TICKET);
    assert.deepEqual(document.content[2].content[0].content[0].content[0].marks, [{ type: 'strong' }]);
    const link = document.content.at(-1)!.content[1];
    assert.deepEqual(link.marks, [{ type: 'link', attrs: { href: TICKET.sourceUrl } }]);
  });

  it('shows an address a browser should not follow as text, not as a link', () => {
    for (const sourceUrl of ['javascript:alert(1)', 'data:text/html,x', 'not an address', 'file:///etc/passwd']) {
      const link = description({ ...TICKET, sourceUrl }).content.at(-1)!.content[1];
      assert.equal(link.text, sourceUrl);
      assert.equal('marks' in link, false, sourceUrl);
    }
  });

  it('never holds an empty text node, which Jira refuses', () => {
    const document = description({ title: '', severity: '', summary: '\n\n', sourceUrl: '', facts: [{ name: 'a', value: '' }], sections: [{ heading: '', lines: ['', ''] }] });
    assert.deepEqual(texts(document), ['No detail was given.']);
    assert.equal(nodes(description(TICKET)).some((node) => node.type === 'text' && node.text === ''), false);
  });

  it('drops control characters', () => {
    const document = description({ ...TICKET, summary: 'a\u0000b\u0007c\u001Bd', facts: [], sections: [], sourceUrl: '' });
    assert.deepEqual(texts(document), ['abcd']);
  });

  it('cuts text that would not fit, says so, and never cuts the link', () => {
    const big = { ...TICKET, summary: 'x'.repeat(TEXT_BUDGET * 2), sections: [{ heading: 'Lost', lines: ['Lost too'] }] };
    const document = description(big);
    const all = texts(document);
    assert.equal(all.join('').length <= TEXT_BUDGET + 100, true);
    assert.equal(all.includes(TICKET.sourceUrl), true);
    assert.equal(all.includes('Lost'), false);
    assert.equal(all.at(-1), 'The rest was left out: Jira holds 32,767 characters here.');
    assert.equal(nodes(document).some((node) => node.type === 'text' && node.text === ''), false);
  });
});

describe('a comment', () => {
  it('turns lines that start with a hyphen into a list', () => {
    const document = comment('The incident changed.\n- Status: New to Active\n- Severity: Low to High\nDone.');
    assert.deepEqual(document.content.map((node) => node.type), ['paragraph', 'bulletList', 'paragraph']);
    assert.deepEqual(texts(document), ['The incident changed.', 'Status: New to Active', 'Severity: Low to High', 'Done.']);
  });

  it('reads a list item by its first two characters and nothing cleverer', () => {
    assert.deepEqual(comment('-').content.map((node) => node.type), ['paragraph']);
    assert.deepEqual(comment('-not a list').content.map((node) => node.type), ['paragraph']);
    assert.deepEqual(comment('*\tindented with a tab').content.map((node) => node.type), ['bulletList']);
    assert.deepEqual(texts(comment('-    spaced out')), ['spaced out']);
  });

  it('takes a line built to make a pattern run slowly in its stride', () => {
    // A hyphen, a long run of spaces, then a character a pattern's "any character" does not match.
    const started = process.hrtime.bigint();
    const document = comment(`- ${' '.repeat(25000)}x\ry`);
    const milliseconds = Number(process.hrtime.bigint() - started) / 1e6;
    assert.deepEqual(document.content.map((node) => node.type), ['bulletList']);
    assert.equal(milliseconds < 100, true, `took ${milliseconds} ms`);
  });

  it('is never empty', () => {
    assert.deepEqual(texts(comment('')), ['No detail was given.']);
    assert.deepEqual(texts(comment(undefined as unknown as string)), ['No detail was given.']);
  });
});

describe('a comment that points at another issue', () => {
  it('is one sentence, with the issue as a link', () => {
    const document = pointer('It is carried on in ', 'SOC-9', 'https://example.atlassian.net/browse/SOC-9');
    assert.deepEqual(document.content.map((node) => node.type), ['paragraph']);
    assert.deepEqual(texts(document), ['It is carried on in ', 'SOC-9', '.']);
    assert.deepEqual(document.content[0].content[1].marks, [{ type: 'link', attrs: { href: 'https://example.atlassian.net/browse/SOC-9' } }]);
  });

  it('names the issue as text when the address is not one a browser should follow', () => {
    const named = pointer('It is carried on in ', 'SOC-9', 'javascript:alert(1)').content[0].content[1];
    assert.deepEqual([named.text, 'marks' in named], ['SOC-9', false]);
  });
});

describe('the description of an issue that carries another on', () => {
  // A document as Jira gives one back, which may hold anything.
  const text = (value: string, marks?: unknown[]) => (marks ? { type: 'text', text: value, marks } : { type: 'text', text: value });
  const paragraph = (...content: unknown[]) => ({ type: 'paragraph', content });
  const item = (...content: unknown[]) => ({ type: 'listItem', content });
  const doc = (...content: unknown[]) => ({ type: 'doc', version: 1, content });
  const from = (said: unknown) => continuation({ key: 'SOC-7', address: 'https://example.atlassian.net/browse/SOC-7', why: ', which Jira would not reopen.', refused: 'The workflow offers no way back.', said });
  // What was copied, after the two paragraphs every such description opens with.
  const copied = (said: unknown) => from(said).content.slice(2);

  it('opens with the closed issue as a link and why it was not reopened, then what that issue said', () => {
    const document = from(doc(paragraph(text('A sign-in from an unfamiliar location.'))));
    assert.deepEqual([document.type, document.version], ['doc', 1]);
    assert.deepEqual(texts(document), ['Continues ', 'SOC-7', ', which Jira would not reopen.', 'The workflow offers no way back.', 'A sign-in from an unfamiliar location.']);
    assert.deepEqual(document.content[0].content[1].marks, [{ type: 'link', attrs: { href: 'https://example.atlassian.net/browse/SOC-7' } }]);
  });

  it('copies what this app writes as it wrote it: paragraphs, line breaks, bold names, headings, lists and the link back', () => {
    const written = description(TICKET);
    assert.deepEqual(copied(written), written.content);
  });

  it('leaves out what belongs to the issue it was added to, and keeps the words around it', () => {
    const said = doc(
      paragraph(text('Before.')),
      { type: 'mediaSingle', attrs: { layout: 'center' }, content: [{ type: 'media', attrs: { id: 'a1', type: 'file', collection: '' } }] },
      { type: 'mediaGroup', content: [{ type: 'media', attrs: { id: 'a2', type: 'file', collection: '' } }] },
      paragraph(text('Seen by '), { type: 'mention', attrs: { id: '5b10', text: '@Sam' } }, text(' '), { type: 'emoji', attrs: { shortName: ':eyes:', text: '\u{1F440}' } }, { type: 'date', attrs: { timestamp: '1767225600000' } }),
      paragraph({ type: 'inlineCard', attrs: { url: 'https://example.atlassian.net/browse/SOC-3' } }, { type: 'status', attrs: { text: 'BLOCKED', color: 'red' } }),
    );
    assert.deepEqual(copied(said).map((node) => node.type), ['paragraph', 'paragraph', 'paragraph']);
    assert.deepEqual(texts(doc(...copied(said))), ['Before.', 'Seen by ', '@Sam', ' ', '\u{1F440}', 'https://example.atlassian.net/browse/SOC-3', 'BLOCKED']);
    assert.equal(nodes(from(said)).every((node) => ['doc', 'paragraph', 'text'].includes(node.type)), true);
  });

  it('keeps the paragraphs and lists inside a table, a panel, a quote and an expand, and the text of a code block', () => {
    const cell = (...content: unknown[]) => ({ type: 'tableCell', attrs: {}, content });
    const said = doc(
      { type: 'table', attrs: { layout: 'default' }, content: [{ type: 'tableRow', content: [cell(paragraph(text('Host'))), cell(paragraph(text('srv-01')))] }] },
      { type: 'panel', attrs: { panelType: 'info' }, content: [paragraph(text('In a panel.'))] },
      { type: 'blockquote', content: [paragraph(text('Quoted.'))] },
      { type: 'expand', attrs: { title: 'More' }, content: [{ type: 'bulletList', content: [item(paragraph(text('Inside.')))] }] },
      { type: 'codeBlock', attrs: { language: 'kql' }, content: [text('SecurityIncident | take 1')] },
      { type: 'rule' },
    );
    assert.deepEqual(copied(said).map((node) => node.type), ['paragraph', 'paragraph', 'paragraph', 'paragraph', 'bulletList', 'paragraph']);
    assert.deepEqual(texts(doc(...copied(said))), ['Host', 'srv-01', 'In a panel.', 'Quoted.', 'Inside.', 'SecurityIncident | take 1']);
  });

  it('makes one flat list of a list with lists inside it, and keeps a numbered list numbered', () => {
    const said = doc({
      type: 'orderedList',
      attrs: { order: 1 },
      content: [
        item(paragraph(text('One')), { type: 'bulletList', content: [item(paragraph(text('One, a'))), item(paragraph(text('One, b')), { type: 'bulletList', content: [item(paragraph(text('One, b, i')))] })] }),
        item(paragraph(text('Two')), paragraph(text('Two, again'))),
        item(),
        'not an item',
      ],
    });
    const [list] = copied(said);
    assert.deepEqual([list.type, 'attrs' in list], ['orderedList', false]);
    assert.deepEqual(list.content.map((entry) => [entry.type, entry.content.length, entry.content[0].type]), Array(6).fill(['listItem', 1, 'paragraph']));
    assert.deepEqual(texts(list), ['One', 'One, a', 'One, b', 'One, b, i', 'Two', 'Two, again']);
  });

  it('keeps the marks it knows, and a link only to an address a browser may follow', () => {
    const said = doc(paragraph(
      text('bold', [{ type: 'strong' }, { type: 'textColor', attrs: { color: '#ff0000' } }]),
      text('link', [{ type: 'link', attrs: { href: 'https://example.com/a', title: 'A', occurrenceKey: 'k' } }]),
      text('script', [{ type: 'link', attrs: { href: 'javascript:alert(1)' } }]),
      text('odd', [{ type: 'link' }, null, 'strong', { type: 'subsup', attrs: { type: 'sub' } }]),
    ));
    assert.deepEqual(copied(said)[0].content, [
      { type: 'text', text: 'bold', marks: [{ type: 'strong' }] },
      { type: 'text', text: 'link', marks: [{ type: 'link', attrs: { href: 'https://example.com/a' } }] },
      { type: 'text', text: 'script' },
      { type: 'text', text: 'odd' },
    ]);
  });

  it('never makes an empty text node, an empty paragraph, an empty list or a line break with nothing after it', () => {
    const said = doc(
      paragraph(),
      paragraph(text('')),
      paragraph({ type: 'hardBreak' }, text('a'), { type: 'hardBreak' }, { type: 'hardBreak' }, text('b'), { type: 'hardBreak' }),
      { type: 'bulletList', content: [item(paragraph(text('')))] },
      { type: 'heading', attrs: { level: 9 }, content: [text('Odd level')] },
      { type: 'heading', attrs: { level: 2 }, content: [] },
      null,
      'text',
      { type: 'paragraph', content: 'not a list' },
    );
    assert.deepEqual(copied(said), [
      { type: 'paragraph', content: [{ type: 'text', text: 'a' }, { type: 'hardBreak' }, { type: 'text', text: 'b' }] },
      { type: 'heading', attrs: { level: 3 }, content: [{ type: 'text', text: 'Odd level' }] },
    ]);
  });

  it('copies nothing from a description that is not a document, and still says what it continues', () => {
    for (const said of [null, undefined, 'plain text', 7, [], { type: 'paragraph', content: [] }, { type: 'doc' }, { type: 'doc', content: 'x' }]) {
      assert.deepEqual(texts(from(said)), ['Continues ', 'SOC-7', ', which Jira would not reopen.', 'The workflow offers no way back.']);
    }
  });

  it('cuts a copy that would not fit, says so, and never cuts the opening', () => {
    const document = from(doc(paragraph(text('x'.repeat(TEXT_BUDGET * 2))), paragraph(text('Lost'))));
    const all = texts(document);
    assert.deepEqual(all.slice(0, 4), ['Continues ', 'SOC-7', ', which Jira would not reopen.', 'The workflow offers no way back.']);
    assert.equal(all.join('').length <= TEXT_BUDGET + 100, true);
    assert.equal(all.includes('Lost'), false);
    assert.equal(all.at(-1), 'The rest was left out: Jira holds 32,767 characters here.');
  });

  it('stops at a depth no document of Jira has, and does not run long on one built to be deep or wide', () => {
    let deep: unknown = paragraph(text('At the bottom'));
    for (let level = 0; level < 5000; level += 1) deep = { type: 'panel', content: [deep] };
    const wide = doc(...Array.from({ length: 20000 }, () => paragraph(text('x'))));
    const started = process.hrtime.bigint();
    assert.deepEqual(copied(doc(deep)), []);
    assert.equal(copied(wide).length, 20000);
    const milliseconds = Number(process.hrtime.bigint() - started) / 1e6;
    assert.equal(milliseconds < 500, true, `took ${milliseconds} ms`);
  });
});
