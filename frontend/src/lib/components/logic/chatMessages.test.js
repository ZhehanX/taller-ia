// src/lib/components/logic/chatMessages.test.js
import { describe, test, expect } from 'vitest';
import { answeredPairs, messagesFromTurns } from './chatMessages.js';

/** @param {any} t */
const turn = (t) => ({
	user: 'Hola', assistant: null, status: 'ok', error: null, rag_mode: 'off', retrieved: 0,
	conversation: 0, trace_id: 1, tokens: 10, tool_calls: 0, finish_reason: null, ...t
});

describe('messagesFromTurns (X17)', () => {
	test('only an answered turn is plain history; the others say why not', () => {
		const msgs = messagesFromTurns([
			turn({ assistant: 'Bon dia', finish_reason: 'stop' }),
			turn({ status: 'error', error: 'aborted', assistant: 'Una resposta a mi' }),
			turn({ status: 'error', error: 'model_error' }),
			turn({ status: 'pending', trace_id: null }),
			turn({ assistant: 'Tallada', finish_reason: 'length', conversation: 1 })
		]);
		expect(msgs.map((m) => [m.role, m.status ?? null])).toEqual([
			['user', null], ['assistant', null],
			['user', null], ['assistant', 'stopped'],
			['user', null], ['assistant', 'error'],
			['user', null], ['assistant', 'pending'],
			['divider', null],
			['user', null], ['assistant', null]
		]);
		expect(msgs[3].content).toBe('Una resposta a mi');
		expect(msgs[5].errorCode).toBe('model_error');
		expect(msgs[10].finishReason).toBe('length');
	});

	test('the comparison only pairs answered turns', () => {
		const msgs = messagesFromTurns([
			turn({ assistant: 'A', rag_mode: 'on', retrieved: 3 }),
			turn({ status: 'error', error: 'aborted', assistant: 'mig' })
		]);
		expect(answeredPairs(msgs)).toEqual([
			{ user: 'Hola', answer: 'A', ragMode: 'on', retrieved: 3, conversation: 0 }
		]);
	});
});
