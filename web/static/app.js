// Download: post the form to /generate and save the PDF it returns.
// Served as a file to satisfy the Content-Security-Policy.
(function () {
    'use strict';

    const form = document.getElementById('calendarForm');
    const button = document.getElementById('download');
    const errorBox = document.getElementById('form-error');
    const BUSY_LABEL = 'Making your PDF…';
    let busy = false;

    const paperOf = (data) => data.get('paper') || 'A1';
    const idleLabel = () => `Download ${paperOf(new FormData(form))} PDF`;

    // Explain a failed request: the server's JSON "detail" (e.g. 400/413/429),
    // otherwise the HTTP status text.
    async function errorMessage(response) {
        const contentType = response.headers.get('content-type') || '';
        if (contentType.includes('application/json')) {
            try {
                const body = await response.json();
                if (body && typeof body.detail === 'string') {
                    return body.detail;
                }
            } catch (ignored) {
                // fall through to the status text
            }
        }
        return response.statusText || `HTTP ${response.status}`;
    }

    function save(blob, filename) {
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        setTimeout(() => window.URL.revokeObjectURL(url), 0);
    }

    // The button names the paper the PDF will be made for.
    form.addEventListener('change', () => {
        if (!busy) button.textContent = idleLabel();
    });

    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const data = new FormData(form);
        busy = true;
        button.disabled = true;
        button.textContent = BUSY_LABEL;
        errorBox.textContent = '';
        try {
            let response;
            try {
                response = await fetch('/generate', { method: 'POST', body: data });
            } catch (networkError) {
                throw new Error('Could not reach the server. Check your connection and try again.');
            }
            if (!response.ok) {
                throw new Error(await errorMessage(response));
            }
            // A blank year is made for the page's default year, as the server does.
            const year = data.get('year') || document.getElementById('year').defaultValue;
            save(await response.blob(), `calendar_${year}_${paperOf(data)}.pdf`);
        } catch (error) {
            errorBox.textContent = error.message;
        } finally {
            busy = false;
            button.disabled = false;
            button.textContent = idleLabel();
        }
    });
})();
