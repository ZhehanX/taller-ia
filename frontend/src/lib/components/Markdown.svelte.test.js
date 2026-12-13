// src/lib/components/Markdown.svelte.test.js
import { describe, test, expect } from 'vitest';
import { render } from '@testing-library/svelte';
import Markdown from './Markdown.svelte';

describe('Markdown.svelte', () => {
	test('renders elements, never markup from the reply', () => {
		const { container } = render(Markdown, {
			props: { text: '**Hola** <img src=x onerror="alert(1)"> <script>alert(2)</script>\n\n| a | b |\n|---|---|\n| 1 | 2 |' }
		});
		expect(container.querySelector('strong')?.textContent).toBe('Hola');
		expect(container.querySelector('img')).toBeNull();
		expect(container.querySelector('script')).toBeNull();
		expect(container.textContent).toContain('<img src=x onerror="alert(1)">');
		expect(container.querySelectorAll('td')).toHaveLength(2);
	});
});
