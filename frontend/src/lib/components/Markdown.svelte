<script>
	// src/lib/components/Markdown.svelte
	// A model's answer as Markdown (X33), from the plain data of
	// $lib/workshop/markdown.js: ordinary elements only, never an HTML string.

	import { parseMarkdown } from '$lib/workshop/markdown.js';

	/** @type {{text: string}} */
	let { text = '' } = $props();

	const blocks = $derived(parseMarkdown(text));
</script>

{#snippet spans(/** @type {any[]} */ nodes)}
	{#each nodes as n, i (i)}
		{#if n.t === 'text'}{n.v}{:else if n.t === 'br'}<br />{:else if n.t === 'code'}<code
				class="rounded bg-gray-200 px-1 font-mono text-[0.85em]">{n.v}</code
			>{:else if n.t === 'b'}<strong>{@render spans(n.c)}</strong>{:else if n.t === 'i'}<em
				>{@render spans(n.c)}</em
			>{:else if n.t === 'a'}<a class="underline" href={n.href} target="_blank" rel="noopener noreferrer"
				>{@render spans(n.c)}</a
			>{/if}
	{/each}
{/snippet}

<div class="space-y-2" data-testid="markdown">
	{#each blocks as b, i (i)}
		{#if b.type === 'p'}
			<p>{@render spans(b.c)}</p>
		{:else if b.type === 'h'}
			<p class="font-semibold {b.level <= 2 ? 'text-base' : ''}">{@render spans(b.c)}</p>
		{:else if b.type === 'code'}
			<pre class="overflow-x-auto rounded bg-gray-800 p-2 font-mono text-xs text-gray-100"><code>{b.text}</code></pre>
		{:else if b.type === 'ul'}
			<ul class="list-disc space-y-0.5 pl-5">
				{#each b.items as item, j (j)}<li>{@render spans(item)}</li>{/each}
			</ul>
		{:else if b.type === 'ol'}
			<ol class="list-decimal space-y-0.5 pl-5" start={b.start}>
				{#each b.items as item, j (j)}<li>{@render spans(item)}</li>{/each}
			</ol>
		{:else if b.type === 'table'}
			<div class="overflow-x-auto">
				<table class="border-collapse text-xs">
					<thead>
						<tr>{#each b.head as cell, j (j)}<th class="border border-gray-300 bg-gray-50 px-2 py-1 text-left">{@render spans(cell)}</th>{/each}</tr>
					</thead>
					<tbody>
						{#each b.rows as row, r (r)}
							<tr>{#each row as cell, j (j)}<td class="border border-gray-300 px-2 py-1">{@render spans(cell)}</td>{/each}</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{:else if b.type === 'hr'}
			<hr class="border-gray-300" />
		{/if}
	{/each}
</div>
