// src/lib/workshop/markdown.js
/**
 * The model's answers as Markdown (X33): `**bold**` and tables were shown
 * with their asterisks and pipes.
 *
 * A small parser into plain data, rendered by Markdown.svelte with ordinary
 * elements: no HTML string is ever inserted into the page ({@html} is not
 * used anywhere), so a reply cannot bring its own markup or scripts. It
 * covers what chat models write: paragraphs, headings, fenced code, bullet
 * and numbered lists, tables, bold, italics, inline code and links (http,
 * https and mailto only). Anything else stays text. The observability panel
 * keeps the raw text: there it is what was sent.
 */

/**
 * @typedef {{t: 'text', v: string} | {t: 'br'} | {t: 'code', v: string}
 *   | {t: 'b' | 'i', c: Inline[]} | {t: 'a', href: string, c: Inline[]}} Inline
 * @typedef {{type: 'p', c: Inline[]} | {type: 'h', level: number, c: Inline[]}
 *   | {type: 'code', lang: string, text: string} | {type: 'ul' | 'ol', start: number, items: Inline[][]}
 *   | {type: 'table', head: Inline[][], rows: Inline[][][]} | {type: 'hr'}} Block
 */

const FENCE = /^\s*(```|~~~)\s*([\w+-]*)\s*$/;
const HEADING = /^(#{1,6})\s+(.*?)\s*#*\s*$/;
const BULLET = /^\s*[-*+]\s+(.*)$/;
const NUMBERED = /^\s*(\d{1,9})[.)]\s+(.*)$/;
const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;

/** @param {string} line */
function cells(line) {
	let s = line.trim();
	if (s.startsWith('|')) s = s.slice(1);
	if (s.endsWith('|') && !s.endsWith('\\|')) s = s.slice(0, -1);
	return s.split(/(?<!\\)\|/).map((c) => inline(c.trim().replace(/\\\|/g, '|')));
}

/**
 * @param {string} text
 * @returns {Block[]}
 */
export function parseMarkdown(text) {
	const lines = (text || '').replace(/\r\n?/g, '\n').split('\n');
	/** @type {Block[]} */
	const blocks = [];
	/** @type {string[]} */
	let paragraph = [];

	const flush = () => {
		if (paragraph.length) blocks.push({ type: 'p', c: inline(paragraph.join('\n')) });
		paragraph = [];
	};

	for (let i = 0; i < lines.length; i++) {
		const line = lines[i];
		const fence = line.match(FENCE);
		if (fence) {
			flush();
			const body = [];
			// An unclosed fence (a reply still streaming) runs to the end.
			for (i++; i < lines.length && !(lines[i].trim().startsWith(fence[1]) && lines[i].trim().replace(/[`~]/g, '') === ''); i++) {
				body.push(lines[i]);
			}
			blocks.push({ type: 'code', lang: fence[2], text: body.join('\n') });
			continue;
		}
		if (!line.trim()) {
			flush();
			continue;
		}
		const heading = line.match(HEADING);
		if (heading) {
			flush();
			blocks.push({ type: 'h', level: heading[1].length, c: inline(heading[2]) });
			continue;
		}
		if (RULE.test(line) && !paragraph.length) {
			blocks.push({ type: 'hr' });
			continue;
		}
		if (line.includes('|') && i + 1 < lines.length && TABLE_RULE.test(lines[i + 1])) {
			flush();
			const head = cells(line);
			const rows = [];
			for (i += 2; i < lines.length && lines[i].includes('|') && lines[i].trim(); i++) rows.push(cells(lines[i]));
			i--;
			blocks.push({ type: 'table', head, rows });
			continue;
		}
		const bullet = line.match(BULLET);
		const numbered = line.match(NUMBERED);
		if (bullet || numbered) {
			flush();
			const ordered = !bullet;
			const items = [];
			const start = numbered ? Number(numbered[1]) : 1;
			for (; i < lines.length; i++) {
				const m = ordered ? lines[i].match(NUMBERED) : lines[i].match(BULLET);
				if (m) {
					items.push([ordered ? m[2] : m[1]]);
				} else if (lines[i].trim() && /^\s{2,}/.test(lines[i]) && items.length) {
					items[items.length - 1].push(lines[i].trim()); // a continued item
				} else {
					break;
				}
			}
			i--;
			blocks.push({ type: ordered ? 'ol' : 'ul', start, items: items.map((parts) => inline(parts.join('\n'))) });
			continue;
		}
		paragraph.push(line);
	}
	flush();
	return blocks;
}

const SAFE_LINK = /^(https?:\/\/|mailto:)/i;

/**
 * Inline Markdown: `code`, **bold**, *italic* / _italic_, [text](url), and
 * line breaks.
 *
 * @param {string} text
 * @returns {Inline[]}
 */
export function inline(text) {
	/** @type {Inline[]} */
	const out = [];
	let buf = '';
	const push = () => {
		if (buf) out.push({ t: 'text', v: buf });
		buf = '';
	};
	for (let i = 0; i < text.length; ) {
		const rest = text.slice(i);
		let m;
		if (rest[0] === '\n') {
			push();
			out.push({ t: 'br' });
			i++;
		} else if ((m = rest.match(/^(`+)([\s\S]+?)\1/))) {
			push();
			out.push({ t: 'code', v: m[2] });
			i += m[0].length;
		} else if ((m = rest.match(/^(\*\*|__)(?=\S)([\s\S]+?\S)\1/))) {
			push();
			out.push({ t: 'b', c: inline(m[2]) });
			i += m[0].length;
		} else if ((m = rest.match(/^(\*|_)(?=\S)([\s\S]+?\S)\1(?![\w*])/)) && !(m[1] === '_' && /\w/.test(text[i - 1] || ''))) {
			push();
			out.push({ t: 'i', c: inline(m[2]) });
			i += m[0].length;
		} else if ((m = rest.match(/^\[([^\]]+)\]\(((?:[^()\s]|\([^()\s]*\))+)\)/))) {
			push();
			if (SAFE_LINK.test(m[2])) out.push({ t: 'a', href: m[2], c: inline(m[1]) });
			else out.push(...inline(m[1]));
			i += m[0].length;
		} else {
			buf += rest[0];
			i++;
		}
	}
	push();
	return out;
}

/**
 * Whether a key press in the chat box sends the message: Enter does,
 * Shift+Enter makes a new line, and so does nothing while an input method is
 * composing (choosing a Chinese character with Enter sent the message, X33).
 *
 * @param {{key: string, shiftKey?: boolean, isComposing?: boolean, keyCode?: number}} e
 */
export function sendsMessage(e) {
	return e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229;
}
