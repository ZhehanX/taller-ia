// src/lib/components/logic/workshopObservations.test.js
import { describe, test, expect } from 'vitest';
import { compareRagRuns, formatBytes } from './workshopObservations.svelte.js';

describe('formatBytes', () => {
	test('formats each magnitude', () => {
		expect(formatBytes(512)).toBe('512 B');
		expect(formatBytes(2048)).toBe('2.0 KB');
		expect(formatBytes(3 * 1024 * 1024)).toBe('3.00 MB');
		expect(formatBytes(null)).toBe('—');
	});
});

describe('compareRagRuns — pairing the A/B turns by question', () => {
	test('pairs an on-run and an off-run of the same question', () => {
		const pairs = compareRagRuns([
			{ ragMode: 'on', question: 'What is a fraction?', sources: [{}, {}], answer: 'A' },
			{ ragMode: 'off', question: 'What is a fraction?', sources: [], answer: 'B' }
		]);

		expect(pairs).toHaveLength(1);
		expect(pairs[0].question).toBe('What is a fraction?');
		expect(pairs[0].on.answer).toBe('A');
		expect(pairs[0].off.answer).toBe('B');
	});

	test('keeps different questions apart', () => {
		const pairs = compareRagRuns([
			{ ragMode: 'on', question: 'q1' },
			{ ragMode: 'on', question: 'q2' }
		]);
		expect(pairs.map((p) => p.question)).toEqual(['q1', 'q2']);
	});

	test('a question run in one mode only leaves the other side empty', () => {
		const pairs = compareRagRuns([{ ragMode: 'on', question: 'q1' }]);
		expect(pairs[0].on).not.toBeNull();
		expect(pairs[0].off).toBeNull();
	});

	test('re-running a mode replaces the previous attempt', () => {
		const pairs = compareRagRuns([
			{ ragMode: 'on', question: 'q1', answer: 'first' },
			{ ragMode: 'on', question: 'q1', answer: 'second' }
		]);
		expect(pairs).toHaveLength(1);
		expect(pairs[0].on.answer).toBe('second');
	});

	test('ignores entries without a question or that are null', () => {
		expect(compareRagRuns(/** @type {any} */ ([null, { ragMode: 'on', question: '  ' }]))).toEqual([]);
		expect(compareRagRuns(/** @type {any} */ (undefined))).toEqual([]);
	});
});
