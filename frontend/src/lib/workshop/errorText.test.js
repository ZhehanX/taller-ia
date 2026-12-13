// src/lib/workshop/errorText.test.js
import { describe, test, expect, beforeAll, beforeEach } from 'vitest';
import { get } from 'svelte/store';
import { waitLocale, locale, _ } from 'svelte-i18n';
import { setupI18n } from '$lib/i18n';
import { apiErrorText, failureText } from './errorText.js';

beforeAll(async () => {
	setupI18n();
	await waitLocale();
});

beforeEach(async () => {
	await locale.set('ca');
	await new Promise((r) => setTimeout(r, 0));
});

const t = (/** @type {string} */ key, /** @type {any} */ options) => get(_)(key, options);

describe('server errors in the student’s language (X26)', () => {
	test('a rate limit says which one', () => {
		const e = { code: 'rate_limited', message: 'You are sending…', data: { reason: 'minute' } };
		expect(apiErrorText(t, e).message).toMatch(/minut/);
		expect(apiErrorText(t, { ...e, data: { reason: 'feedback' } }).message).not.toBe(e.message);
	});

	test('a message too long carries its numbers and the step-5 cap', () => {
		const out = apiErrorText(t, {
			code: 'context_overflow', message: 'This message does not fit…',
			data: { needed: 5000, limit: 2000, step5_cap: true }
		});
		expect(out.message).not.toMatch(/does not fit/);
		expect(out.hint).toMatch(/5000/);
		expect(out.hint).toMatch(/pas 5/);
	});

	test('upload errors have their own words, with the numbers', () => {
		const out = apiErrorText(t, { code: 'too_large', message: 'The file is larger than 10 MB.', data: { mb: 10 } }, 'document');
		expect(out.message).toMatch(/10 MB/);
		expect(out.message).not.toMatch(/larger/);
	});

	test('a failed turn says it, with its hint', () => {
		const out = failureText(t, { type: 'model_error', message: 'The model service…', hint_code: 'model_timeout' });
		expect(out.message).not.toMatch(/model service/);
		expect(out.hint).not.toBe('');
		expect(failureText(t, { type: 'tool_limit', limit: 3 }).message).toMatch(/3/);
	});

	test('an unknown code keeps the server’s English', () => {
		expect(apiErrorText(t, { code: 'brand_new', message: 'Something new.' }).message).toBe('Something new.');
		expect(failureText(t, { type: 'brand_new', message: 'X', hint: 'Y' })).toEqual({ message: 'X', hint: 'Y' });
	});
});
