// Client behaviour for the calendar form (served as a file to satisfy CSP).
const form = document.getElementById('calendarForm');
const submitBtn = document.getElementById('submitBtn');
const container = document.querySelector('.container');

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

form.addEventListener('submit', async function(e) {
    e.preventDefault();

    // Show loading state
    container.classList.add('loading');
    submitBtn.disabled = true;

    try {
        // Create FormData from form
        const formData = new FormData(form);

        // Send request
        const response = await fetch('/generate', {
            method: 'POST',
            body: formData
        });

        if (!response.ok) {
            throw new Error(await errorMessage(response));
        }

        // Get the PDF as a blob
        const blob = await response.blob();

        // Create download link
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        const year = formData.get('year');
        const paper = formData.get('paper') || 'A1';
        a.download = `calendar_${year}_${paper}.pdf`;
        document.body.appendChild(a);
        a.click();

        // Cleanup
        window.URL.revokeObjectURL(url);
        document.body.removeChild(a);

    } catch (error) {
        alert('Error generating calendar: ' + error.message);
    } finally {
        // Reset loading state
        container.classList.remove('loading');
        submitBtn.disabled = false;
    }
});
