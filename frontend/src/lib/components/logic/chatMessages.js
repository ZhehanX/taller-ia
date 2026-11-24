// src/lib/components/logic/chatMessages.js
/**
 * The chat as the page shows it, built from the server's turns
 * (`GET /workshop/api/state`).
 *
 * Only a turn that ended with an answer is history: the model reads it again
 * with the next messages. A turn the student stopped, one that failed, and
 * one with no answer yet are not, and the chat says so under each (X17), so
 * what the student reads is what the model will get.
 */

/**
 * @typedef {{role: string, content: string, ragMode?: string, status?: string,
 *   errorCode?: string, errorMessage?: string, hint?: string, retrieved?: number,
 *   conversation?: number, traceId?: number | null, tokens?: number | null,
 *   toolCalls?: number, frame?: any, finishReason?: string | null}} ChatMessage
 *   status: undefined for an answer that is history; 'error', 'stopped' or
 *   'pending' for one that is not. role 'divider' starts a new conversation.
 */

/**
 * @param {Array<any>} turns
 * @returns {Array<ChatMessage>}
 */
export function messagesFromTurns(turns) {
	/** @type {Array<ChatMessage>} */
	const out = [];
	/** @type {number | null} */
	let previous = null;
	for (const t of turns || []) {
		if (previous !== null && t.conversation !== previous) out.push({ role: 'divider', content: '' });
		previous = t.conversation;
		out.push({
			role: 'user',
			content: t.user,
			ragMode: t.rag_mode,
			retrieved: t.retrieved || 0,
			conversation: t.conversation,
			traceId: t.trace_id ?? null,
			tokens: t.tokens ?? null,
			toolCalls: t.tool_calls || 0
		});
		if (t.status === 'ok') {
			out.push({ role: 'assistant', content: t.assistant || '', finishReason: t.finish_reason || null });
		} else if (t.status === 'error' && t.error === 'aborted') {
			// What the student had seen before pressing Stop.
			out.push({ role: 'assistant', content: t.assistant || '', status: 'stopped' });
		} else if (t.status === 'error') {
			out.push({ role: 'assistant', content: t.assistant || '', status: 'error', errorCode: t.error });
		} else {
			out.push({ role: 'assistant', content: '', status: 'pending' });
		}
	}
	return out;
}

/**
 * Question and answer pairs for the A/B comparison (D3): answered turns only.
 *
 * @param {Array<ChatMessage>} msgs
 */
export function answeredPairs(msgs) {
	const out = [];
	for (let i = 0; i < msgs.length - 1; i++) {
		if (msgs[i].role === 'user' && msgs[i + 1].role === 'assistant' && !msgs[i + 1].status) {
			out.push({
				user: msgs[i].content,
				answer: msgs[i + 1].content,
				ragMode: msgs[i].ragMode || 'on',
				retrieved: msgs[i].retrieved || 0,
				conversation: msgs[i].conversation
			});
		}
	}
	return out;
}
