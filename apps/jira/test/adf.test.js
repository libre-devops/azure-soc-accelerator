'use strict';

const assert = require('node:assert/strict');
const { describe, it } = require('node:test');

const { description, comment, TEXT_BUDGET } = require('../src/adf');

const TICKET = {
  title: 'Incident 7001',
  severity: 'High',
  summary: 'A sign-in from an unfamiliar location.\nSeen twice.\n\nSecond paragraph.',
  sourceUrl: 'https://security.microsoft.com/incident2/7001/overview',
  facts: [{ name: 'Incident number', value: '7001' }, { name: 'Tactics', value: '' }, { name: '', value: 'No name' }],
  sections: [{ heading: 'Alerts', lines: ['One', '', 'Two'] }, { heading: 'Nothing here', lines: [] }, { heading: '', lines: ['Loose'] }],
};

// Every piece of text in a document, in order.
function texts(node) {
  if (node.type === 'text') return [node.text];
  return (node.content ?? []).flatMap(texts);
}

// Every node, so a test can ask whether any breaks a rule.
function nodes(node) {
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
      'Incident: ',
      'https://security.microsoft.com/incident2/7001/overview',
    ]);
  });

  it('keeps a line break inside a paragraph', () => {
    assert.deepEqual(description(TICKET).content[0].content.map((node) => node.type), ['text', 'hardBreak', 'text']);
  });

  it('shows a fact name in bold and links the incident', () => {
    const document = description(TICKET);
    assert.deepEqual(document.content[2].content[0].content[0].content[0].marks, [{ type: 'strong' }]);
    const link = document.content.at(-1).content[1];
    assert.deepEqual(link.marks, [{ type: 'link', attrs: { href: TICKET.sourceUrl } }]);
  });

  it('shows an address a browser should not follow as text, not as a link', () => {
    for (const sourceUrl of ['javascript:alert(1)', 'data:text/html,x', 'not an address', 'file:///etc/passwd']) {
      const link = description({ ...TICKET, sourceUrl }).content.at(-1).content[1];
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
    assert.deepEqual(texts(comment(undefined)), ['No detail was given.']);
  });
});
