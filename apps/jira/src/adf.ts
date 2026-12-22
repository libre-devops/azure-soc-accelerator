// Jira takes a description and a comment in Atlassian Document Format: a tree of nodes, not text.
// These build that tree from a ticket in the form no ticket system owns, and from a plain note.

import type { Ticket } from './contract';

// Jira refuses a description or a comment over 32,767 characters. The text is cut short of that,
// and the document says so when it was.
export const TEXT_BUDGET = 30000;

// The nodes this app writes. Atlassian Document Format has many more, and none of them is needed.
export interface Mark {
  type: string;
  attrs?: { href: string };
}

export interface TextNode {
  type: 'text';
  text: string;
  marks?: Mark[];
}

export interface HardBreak {
  type: 'hardBreak';
}

export type Inline = TextNode | HardBreak;

export interface Paragraph {
  type: 'paragraph';
  content: Inline[];
}

export interface Heading {
  type: 'heading';
  attrs: { level: number };
  content: Inline[];
}

export interface ListItem {
  type: 'listItem';
  content: Paragraph[];
}

export interface BulletList {
  type: 'bulletList';
  content: ListItem[];
}

export interface OrderedList {
  type: 'orderedList';
  content: ListItem[];
}

export type Block = Paragraph | Heading | BulletList | OrderedList;

export interface Document {
  type: 'doc';
  version: 1;
  content: Block[];
}

// A node or a mark as Jira gave it, in a document people have edited. Every part is optional and
// is checked where it is read.
interface Given {
  type?: unknown;
  text?: unknown;
  marks?: unknown;
  content?: unknown;
  attrs?: { href?: unknown; level?: unknown; text?: unknown; url?: unknown };
}

// What Jira gave as a list, or an empty list when it is not one.
function given(value: unknown): (Given | null | undefined)[] {
  return Array.isArray(value) ? value : [];
}

function present<T>(value: T | null): value is T {
  return value !== null;
}

class Writer {
  private left: number;
  cut: boolean;

  constructor(budget = TEXT_BUDGET) {
    this.left = budget;
    this.cut = false;
  }

  // A text node, or null when there is nothing to say or no room left. Control characters are
  // dropped: Jira refuses a document that holds them.
  text(value: unknown, marks?: Mark[]): TextNode | null {
    // eslint-disable-next-line no-control-regex
    const whole = String(value ?? '').replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g, '');
    if (whole.length === 0) return null;
    if (this.left <= 0) {
      this.cut = true;
      return null;
    }
    const kept = whole.slice(0, this.left);
    if (kept.length < whole.length) this.cut = true;
    this.left -= kept.length;
    return marks ? { type: 'text', text: kept, marks } : { type: 'text', text: kept };
  }
}

function paragraph(content: Inline[]): Paragraph {
  return { type: 'paragraph', content };
}

function bulletList(items: Inline[][]): BulletList {
  return { type: 'bulletList', content: items.map((content) => ({ type: 'listItem', content: [paragraph(content)] })) };
}

// Plain text as blocks: a blank line ends a paragraph, a line break inside one is kept, and a run
// of lines that start with a hyphen becomes a list.
function blocks(writer: Writer, value: unknown): Block[] {
  const found: Block[] = [];
  let inline: Inline[] = [];
  let items: Inline[][] = [];
  const endParagraph = () => {
    if (inline.length > 0) found.push(paragraph(inline));
    inline = [];
  };
  const endList = () => {
    if (items.length > 0) found.push(bulletList(items));
    items = [];
  };

  for (const raw of String(value ?? '').split(/\r?\n/)) {
    const line = raw.trim();
    if (line === '') {
      endParagraph();
      endList();
      continue;
    }
    // A list item is a hyphen or an asterisk and then a space. It is read by position, not with
    // a pattern: a pattern that takes the space and the rest of the line can be made to run for
    // seconds by a line built for it, and this text comes from an incident.
    if ((line[0] === '-' || line[0] === '*') && line.length > 1 && line[1].trim() === '') {
      endParagraph();
      const node = writer.text(line.slice(1).trimStart());
      if (node) items.push([node]);
      continue;
    }
    endList();
    const node = writer.text(line);
    if (node) {
      if (inline.length > 0) inline.push({ type: 'hardBreak' });
      inline.push(node);
    }
  }
  endParagraph();
  endList();
  return found;
}

// Whether an address is one a browser may follow.
function followable(address: string): boolean {
  try {
    return ['https:', 'http:'].includes(new URL(address).protocol);
  } catch {
    // Not an address at all.
    return false;
  }
}

// Words that link to an address, only when the address is one a browser may follow; anything else
// is shown as text. With no words, the address itself is what is shown.
function linked(writer: Writer, address: string, words: string = address): TextNode | null {
  return writer.text(words, followable(address) ? [{ type: 'link', attrs: { href: address } }] : undefined);
}

function finish(writer: Writer, content: Block[]): Document {
  if (writer.cut) {
    content.push(paragraph([{ type: 'text', text: 'The rest was left out: Jira holds 32,767 characters here.', marks: [{ type: 'em' }] }]));
  }
  if (content.length === 0) content.push(paragraph([{ type: 'text', text: 'No detail was given.' }]));
  return { type: 'doc', version: 1, content };
}

// The issue's description: the summary, the facts that have a value, each section under its
// heading, and a link to where the ticket came from: an incident, an alert, or whatever a caller
// of intake gave.
export function description(ticket: Ticket): Document {
  const writer = new Writer();
  // The link is written first so that it is never the part that is cut, and placed last.
  const link = ticket.sourceUrl ? linked(writer, ticket.sourceUrl) : null;
  const label = link ? writer.text('Source: ') : null;

  const content = blocks(writer, ticket.summary);

  const facts: Inline[][] = [];
  for (const fact of ticket.facts) {
    if (fact.value === '') continue;
    const name = fact.name === '' ? null : writer.text(`${fact.name}: `, [{ type: 'strong' }]);
    const value = writer.text(fact.value);
    if (value) facts.push(name ? [name, value] : [value]);
  }
  if (facts.length > 0) content.push(bulletList(facts));

  for (const section of ticket.sections) {
    const heading = writer.text(section.heading);
    if (heading) content.push({ type: 'heading', attrs: { level: 3 }, content: [heading] });
    const lines = section.lines.map((line) => writer.text(line)).filter(present);
    if (lines.length > 0) content.push(bulletList(lines.map((line) => [line])));
  }

  if (link) content.push(paragraph(label ? [label, link] : [link]));
  return finish(writer, content);
}

// A comment from a plain note.
export function comment(note: string): Document {
  const writer = new Writer();
  return finish(writer, blocks(writer, note));
}

// A comment of one sentence that names another issue and links to it: the words before the issue,
// the issue's key as the link, and a full stop.
export function pointer(words: string, key: string, address: string): Document {
  const writer = new Writer();
  return finish(writer, [paragraph([writer.text(words), linked(writer, address, key), writer.text('.')].filter(present))]);
}

// How text may be marked in a copy. A mark that is left out only loses emphasis, and Jira takes any
// subset of the marks it gave.
const COPIED_MARKS = ['strong', 'em', 'code', 'strike', 'underline'];
// How far into a document a copy looks. Jira's own documents are a few levels deep.
const COPY_DEPTH = 12;

function copiedMarks(marks: unknown): Mark[] | undefined {
  const kept: Mark[] = [];
  for (const mark of given(marks)) {
    const type = mark?.type;
    const href = mark?.attrs?.href;
    if (typeof type === 'string' && COPIED_MARKS.includes(type)) kept.push({ type });
    else if (type === 'link' && typeof href === 'string' && followable(href)) {
      kept.push({ type: 'link', attrs: { href } });
    }
  }
  return kept.length > 0 ? kept : undefined;
}

// The text of a line, copied: text with its marks, and a line break between two pieces of text. A
// mention, an emoji, a status or a smart link is copied as the words it shows, when it has any.
function copiedInline(writer: Writer, nodes: unknown): Inline[] {
  const found: Inline[] = [];
  for (const node of given(nodes)) {
    if (node === null || typeof node !== 'object') continue;
    if (node.type === 'hardBreak') {
      if (found.length > 0 && found[found.length - 1].type !== 'hardBreak') found.push({ type: 'hardBreak' });
      continue;
    }
    const shown = node.type === 'text' ? node.text : (node.attrs?.text ?? node.attrs?.url ?? '');
    const text = typeof shown === 'string' ? writer.text(shown, node.type === 'text' ? copiedMarks(node.marks) : undefined) : null;
    if (text) found.push(text);
  }
  while (found.length > 0 && found[found.length - 1].type === 'hardBreak') found.pop();
  return found;
}

// The blocks of a document, copied. Paragraphs, headings and lists are kept, a list as one flat
// list of lines. Of anything else (a table, a panel, a quote, a picture) only the paragraphs and
// lists inside it are kept, and of a block that holds text directly (a code block, a task) its
// text as a paragraph.
function copiedBlocks(writer: Writer, nodes: unknown, depth = 0): Block[] {
  const found: Block[] = [];
  if (depth > COPY_DEPTH) return found;
  for (const node of given(nodes)) {
    if (node === null || typeof node !== 'object') continue;
    const children = given(node.content);

    if (node.type === 'bulletList' || node.type === 'orderedList') {
      const items: Inline[][] = [];
      for (const item of children) {
        for (const block of copiedBlocks(writer, item?.content, depth + 1)) {
          if (block.type === 'bulletList' || block.type === 'orderedList') {
            for (const inner of block.content) items.push(inner.content[0].content);
          } else if (Array.isArray(block.content) && block.content.length > 0) {
            items.push(block.content);
          }
        }
      }
      if (items.length > 0) found.push({ ...bulletList(items), type: node.type });
    } else if (node.type === 'heading') {
      const inline = copiedInline(writer, children);
      const asked = node.attrs?.level;
      const level = typeof asked === 'number' && Number.isInteger(asked) && asked >= 1 && asked <= 6 ? asked : 3;
      if (inline.length > 0) found.push({ type: 'heading', attrs: { level }, content: inline });
    } else if (node.type === 'paragraph' || children.some((child) => child?.type === 'text')) {
      const inline = copiedInline(writer, children);
      if (inline.length > 0) found.push(paragraph(inline));
    } else {
      found.push(...copiedBlocks(writer, children, depth + 1));
    }
  }
  return found;
}

// What a continuation is written from.
export interface Continuation {
  // The closed issue's key.
  key: string;
  // The closed issue's address.
  address: string;
  // The rest of the opening sentence, after the key.
  why: string;
  // Why Jira would not reopen the closed issue, in a sentence.
  refused: string;
  // The closed issue's description, as Jira gave it.
  said: unknown;
}

// The description of an issue that carries an incident on from a closed one: a first paragraph that
// names the closed issue, links to it and says why it was not reopened, Jira's own reason, and then
// what the closed issue said. That is copied and not passed on as it stands: a description people
// have edited can hold pictures, tables and mentions that belong to the issue they were added to,
// and Jira refuses a new issue that repeats them. Only the kinds of node this app writes itself are
// kept, and of everything else its text. The opening is written first, so it is never the part cut.
export function continuation({ key, address, why, refused, said }: Continuation): Document {
  const writer = new Writer();
  const content: Block[] = [paragraph([writer.text('Continues '), linked(writer, address, key), writer.text(why)].filter(present))];
  const reason = writer.text(refused);
  if (reason) content.push(paragraph([reason]));
  const closed = said as Given | null | undefined;
  if (closed !== null && typeof closed === 'object' && closed.type === 'doc') content.push(...copiedBlocks(writer, closed.content));
  return finish(writer, content);
}
