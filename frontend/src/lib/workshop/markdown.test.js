// src/lib/workshop/markdown.test.js
import { describe, test, expect } from 'vitest';
import { inline, parseMarkdown, sendsMessage } from './markdown.js';

describe('parseMarkdown (X33)', () => {
	test('what chat models write', () => {
		const blocks = parseMarkdown(
			'# Resum\n\nLa **fotosíntesi** passa als *cloroplasts*.\n\n- llum\n- aigua\n\n1. un\n2. dos\n\n```py\nprint(1)\n```'
		);
		expect(blocks.map((b) => b.type)).toEqual(['h', 'p', 'ul', 'ol', 'code']);
		expect(blocks[1]).toEqual({
			type: 'p',
			c: [
				{ t: 'text', v: 'La ' }, { t: 'b', c: [{ t: 'text', v: 'fotosíntesi' }] },
				{ t: 'text', v: ' passa als ' }, { t: 'i', c: [{ t: 'text', v: 'cloroplasts' }] },
				{ t: 'text', v: '.' }
			]
		});
		expect(blocks[4]).toEqual({ type: 'code', lang: 'py', text: 'print(1)' });
	});

	test('a table', () => {
		const [table] = parseMarkdown('| Mes | Pluja |\n|---|---:|\n| gener | 40 |\n| febrer | 35 |');
		expect(table.type).toBe('table');
		const t = /** @type {any} */ (table);
		expect(t.head.map((/** @type {any} */ c) => c[0].v)).toEqual(['Mes', 'Pluja']);
		expect(t.rows.map((/** @type {any} */ r) => r.map((/** @type {any} */ c) => c[0].v))).toEqual([['gener', '40'], ['febrer', '35']]);
	});

	test('an answer still streaming does not break', () => {
		expect(parseMarkdown('Mira:\n```js\nconst a').at(-1)).toEqual({ type: 'code', lang: 'js', text: 'const a' });
		expect(inline('**a mig')).toEqual([{ t: 'text', v: '**a mig' }]);
	});

	test('links only to the web or mail; anything else stays text', () => {
		expect(inline('[docs](https://example.org)')).toEqual([{ t: 'a', href: 'https://example.org', c: [{ t: 'text', v: 'docs' }] }]);
		expect(inline('[clic](javascript:alert(1))')).toEqual([{ t: 'text', v: 'clic' }]);
		expect(inline('una_variable_llarga')).toEqual([{ t: 'text', v: 'una_variable_llarga' }]);
	});
});

describe('sendsMessage (X33)', () => {
	test('Enter sends; Shift+Enter and an input method choosing a character do not', () => {
		expect(sendsMessage({ key: 'Enter' })).toBe(true);
		expect(sendsMessage({ key: 'Enter', shiftKey: true })).toBe(false);
		expect(sendsMessage({ key: 'Enter', isComposing: true })).toBe(false);
		expect(sendsMessage({ key: 'Enter', keyCode: 229 })).toBe(false);
		expect(sendsMessage({ key: 'a' })).toBe(false);
	});
});
