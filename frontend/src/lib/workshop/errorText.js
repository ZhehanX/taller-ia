// src/lib/workshop/errorText.js
/**
 * Server errors in the student's language (X26).
 *
 * The server answers with an English `detail` and a stable `code`, plus what
 * the code needs (`reason`, `hint_code`, numbers). These tables turn a code
 * into a locale key; the English text from the server is the fallback for
 * anything they do not know.
 */

/** API error codes, and those that depend on `reason`. */
const API = {
	not_configured: 'waitNotConfigured',
	teacher_first: 'waitTeacherFirst',
	not_submitted: 'err_notSubmitted',
	empty: 'err_empty',
	consent_outdated: 'err_consentOutdated',
	kb_unavailable: 'kbUnreachable',
	context_overflow: 'err_tooLong'
};

/** @type {Record<string, Record<string, string>>} */
const BY_REASON = {
	rate_limited: { minute: 'err_rateMinute', day: 'err_rateDay', feedback: 'err_rateFeedback', running: 'err_running' },
	not_ready: {
		engine_missing: 'engineMissing',
		kb_none: 'kbNoDocument',
		kb_processing: 'kbProcessing',
		kb_failed: 'kbFailed',
		kb_unavailable: 'kbNotAvailable',
		kb_unreachable: 'kbUnreachable',
		kb_down: 'err_kbDown'
	}
};

/** Upload errors (`POST /document`), which share codes like `empty` with others. */
const DOCUMENT = {
	too_large: 'err_doc_too_large',
	unsupported: 'err_doc_unsupported',
	empty: 'err_doc_empty',
	unreadable: 'err_doc_unreadable',
	too_long: 'err_doc_too_long'
};

/** Why a chat turn or a feedback run failed: LambError kinds and the tool's own. */
const KINDS = {
	unauthorized: 'err_lamb_unauthorized',
	forbidden: 'err_lamb_forbidden',
	rate_limited: 'err_lamb_rate_limited',
	rejected: 'err_lamb_rejected',
	unavailable: 'err_lamb_unavailable',
	http_error: 'err_lamb_http_error',
	unreachable: 'err_lamb_unreachable',
	timeout: 'err_lamb_timeout',
	model_error: 'modelError',
	empty_answer: 'err_lamb_empty_answer',
	tool_limit: 'err_lamb_tool_limit',
	context_overflow: 'err_toolsTooLong',
	unreadable: 'fb_err_unreadable',
	no_criteria: 'fb_err_no_criteria'
};

const HINTS = {
	model_timeout: 'hint_model_timeout',
	model_too_long: 'hint_model_too_long',
	send_again: 'hint_send_again',
	simpler: 'hint_simpler'
};

/**
 * @typedef {(key: string, options?: {values?: Record<string, any>, default?: string}) => string} Translate
 */

/**
 * The words for an API error (a WorkshopApiError).
 *
 * @param {Translate} t - svelte-i18n's `$_`
 * @param {{code?: string, message?: string, data?: any}} e
 * @param {string} [context] - 'document' for the upload
 * @returns {{message: string, hint: string}}
 */
export function apiErrorText(t, e, context = '') {
	const data = e?.data || {};
	const code = e?.code || '';
	const key =
		(context === 'document' && /** @type {Record<string, string>} */ (DOCUMENT)[code]) ||
		BY_REASON[code]?.[data.reason] ||
		/** @type {Record<string, string>} */ (API)[code];
	const message = key ? t(`workshop.${key}`, { values: data, default: e?.message || '' }) : e?.message || '';
	return { message, hint: overflowHint(t, data) || (key ? '' : data.hint || '') };
}

/**
 * The words for a failed chat turn (an `error` frame) or feedback run.
 *
 * @param {Translate} t
 * @param {{type?: string, message?: string, hint?: string, hint_code?: string, [k: string]: any}} data
 * @returns {{message: string, hint: string}}
 */
export function failureText(t, data) {
	const key = /** @type {Record<string, string>} */ (KINDS)[data?.type || ''];
	const message = key ? t(`workshop.${key}`, { values: data, default: data?.message || '' }) : data?.message || '';
	const hintKey = /** @type {Record<string, string>} */ (HINTS)[data?.hint_code || ''];
	const hint =
		overflowHint(t, data) ||
		(hintKey ? t(`workshop.${hintKey}`, { default: data?.hint || '' }) : data?.hint || '');
	return { message, hint };
}

/**
 * "About N tokens; the limit is M", and the step-5 cap when it was the limit.
 * @param {Translate} t
 * @param {any} data
 */
function overflowHint(t, data) {
	if (data?.needed == null || data?.limit == null) return '';
	const numbers = t('workshop.err_overflowNumbers', {
		values: { needed: data.needed, limit: data.limit },
		default: `About ${data.needed} tokens; the limit is ${data.limit}.`
	});
	return data.step5_cap
		? `${numbers} ${t('workshop.err_capHint', { default: 'You chose to let the model read less in step 5: choose a higher limit there.' })}`
		: numbers;
}
