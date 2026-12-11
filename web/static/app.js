// Download: post the form to /generate and save the PDF it returns.
// Served as a file to satisfy the Content-Security-Policy.
(function () {
    'use strict';

    const form = document.getElementById('calendarForm');
    const button = document.getElementById('download');
    const errorBox = document.getElementById('form-error');
    const BUSY_LABEL = 'Making your PDF…';
    let busy = false;

    const yearInput = document.getElementById('year');
    const paperOf = (data) => data.get('paper') || 'A1';
    const idleLabel = () => `Download ${paperOf(new FormData(form))} PDF`;

    // '' if the server takes the year, else why not. A blank year is fine (the
    // server makes the page's default year), unless the number field holds
    // text it could not read, which it also reports as blank.
    function yearProblem(value) {
        const min = +yearInput.min;
        const max = +yearInput.max;
        const blank = value === '' && !(yearInput.validity && yearInput.validity.badInput);
        if (blank || (/^[0-9]+$/.test(value) && +value >= min && +value <= max)) {
            return '';
        }
        return `Year must be a whole number between ${min} and ${max}`;
    }

    // Explain a failed request: the server's JSON "detail" (a string, e.g.
    // 400/413/429, or FastAPI's 422 list of errors), otherwise the status text.
    async function errorMessage(response) {
        const contentType = response.headers.get('content-type') || '';
        if (contentType.includes('application/json')) {
            try {
                const body = await response.json();
                if (body && typeof body.detail === 'string') {
                    return body.detail;
                }
                if (body && Array.isArray(body.detail) && body.detail.length
                        && typeof body.detail[0].msg === 'string') {
                    return body.detail[0].msg;
                }
            } catch (ignored) {
                // fall through to the status text
            }
        }
        return response.statusText || `Request failed (HTTP ${response.status})`;
    }

    // The server's filename from Content-Disposition, else one for year and paper.
    function downloadName(response, data) {
        const disposition = response.headers.get('content-disposition') || '';
        const named = /filename="([^"]+)"/.exec(disposition);
        if (named) {
            return named[1];
        }
        // A blank year is made for the page's default year, as the server does.
        const year = parseInt(data.get('year') || yearInput.defaultValue, 10);
        return `calendar_${year}_${paperOf(data)}.pdf`;
    }

    function save(blob, filename) {
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        // Some browsers start the download after click() returns: keep the URL a while.
        setTimeout(() => window.URL.revokeObjectURL(url), 10000);
    }

    // The button names the paper the PDF will be made for.
    form.addEventListener('change', () => {
        if (!busy) button.textContent = idleLabel();
    });

    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (busy) return;
        const data = new FormData(form);
        const problem = yearProblem(data.get('year') || '');
        if (problem) {
            errorBox.textContent = problem;
            return;
        }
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
            save(await response.blob(), downloadName(response, data));
        } catch (error) {
            errorBox.textContent = error.message;
        } finally {
            busy = false;
            button.disabled = false;
            button.textContent = idleLabel();
        }
    });
})();
