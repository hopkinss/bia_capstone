# -*- coding: utf-8 -*-
import os
import io
from flask import Flask, request, render_template_string, redirect, url_for, send_file
from google.cloud import storage as gcs
import vertexai
from google.cloud import aiplatform

# Import your existing logic and settings
from main import (
    settings, generate_qmd_from_r, run_pipeline_for_new_r, list_qmd_files, _SOURCE_PREFIX
)

app = Flask(__name__)

# Initialize Vertex AI with Quota Project for local ADC
vertexai.init(project=settings.gcp_project_id, location=settings.gcp_location)
aiplatform.init(project=settings.gcp_project_id, location=settings.gcp_location)

HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>R Documentation Agent</title>
    <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/github-markdown-css/5.2.0/github-markdown.min.css">
    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
    <script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
    <style>
        .preview-window {
            height: 75vh;
            overflow-y: auto;
            background-color: white !important;
            padding: 2.5rem !important;
            border: 1px solid #dee2e6;
        }
        .sticky-preview {
            position: sticky;
            top: 2rem;
            align-self: start;
        }
    </style>
</head>
<body class="container mt-5">
    <div class="row">
        <div class="col-md-5">
            <form id="gen-form" method="post" enctype="multipart/form-data" class="card p-4 shadow-sm mb-4">
                <div class="mb-3">
                    <label class="form-label"><i class="fa-brands fa-r-project me-2"></i>R Source File (.R)</label>
                    <input type="file" name="r_file" class="form-control" accept=".R" required>
                </div>
                <div class="mb-3 form-check">
                    <input type="checkbox" name="run_indexing" class="form-check-input" id="indexCheck">
                    <label class="form-check-label" for="indexCheck">Update Vector Search Index <br><small class="text-muted">Warning: slow, 30+ mins</small></label>
                </div>
                <button type="submit" class="btn btn-primary w-100">
                    <i class="fa-solid fa-file-code me-2"></i>Generate Documentation
                </button>
            </form>
            
            {% if message %}
            <div id="status-message" class="alert alert-info">
                <i class="fa-solid fa-circle-info me-2"></i>{{ message }}
            </div>
            {% endif %}

            <hr class="my-4">
            
            <div class="card shadow-sm mb-4">
                <div class="card-header bg-light">
                    <h5 class="mb-0"><i class="fa-solid fa-file-arrow-down me-2"></i>Download QMD Files</h5>
                </div>
                <div>
                    <div class="list-group list-group-flush">
                    {% for file in qmd_files %}
                        <a href="{{ url_for('download_file', filename=file) }}" class="list-group-item list-group-item-action d-flex justify-content-between align-items-center">
                            <span><i class="fa-solid fa-file-code text-primary me-2"></i>{{ file.split('/')[-1].replace('.qmd', '') }}</span>
                            <i class="fa-solid fa-download text-muted"></i>
                        </a>
                    {% else %}
                        <div class="list-group-item text-muted">No documentation generated yet.</div>
                    {% endfor %}
                    </div>
                </div>
            </div>
        </div>

        <div class="col-md-7 sticky-preview">
            <div class="card shadow-sm h-100">
                <div class="card-header bg-light">
                    <h5 class="mb-0"><i class="fa-solid fa-file-contract me-2"></i>Document Preview</h5>
                </div>
                <div class="card-body preview-window markdown-body" id="preview-pane">
                    {% if qmd_content %}
                        <!-- Rendered HTML will be injected here -->
                    {% else %}
                        <p class="text-muted text-center mt-5">Rendered documentation will appear here after generation.</p>
                    {% endif %}
                </div>
            </div>
        </div>
    </div>

    <script>
        document.getElementById('gen-form').onsubmit = function() {
            const pane = document.getElementById('preview-pane');
            pane.innerHTML = '<p class="text-muted text-center mt-5"><i class="fa-solid fa-spinner fa-spin me-2"></i>Generating documentation...</p>';
        };

        // Auto-hide the status message after 10 seconds
        const statusMsg = document.getElementById('status-message');
        if (statusMsg) {
            setTimeout(() => {
                statusMsg.style.transition = 'opacity 1s ease-out';
                statusMsg.style.opacity = '0';
                setTimeout(() => {
                    statusMsg.remove();
                }, 1000);
            }, 10000);
        }
    </script>

    {% if qmd_content %}
    <script>
        let mdText = {{ qmd_content|tojson }};
        // Strip YAML front matter (the part between ---) for a cleaner preview
        mdText = mdText.replace(/^---[\s\S]*?---/, '');
        document.getElementById('preview-pane').innerHTML = marked.parse(mdText);
    </script>
    {% endif %}
</body>
</html>
"""

@app.route('/', methods=['GET', 'POST'])
def upload_page():
    message = None
    qmd_content = None
    if request.method == 'POST':
        r_file = request.files.get('r_file')

        if r_file and r_file.filename != '':
            client = gcs.Client(project=settings.gcp_project_id)
            bucket = client.bucket(settings.gcs_bucket_name)

            # Upload R file to GCS
            r_blob_name = f"{_SOURCE_PREFIX}/{r_file.filename}"
            bucket.blob(r_blob_name).upload_from_file(r_file)

            # Handle Generation and optional Indexing
            run_indexing = request.form.get('run_indexing')
            if run_indexing:
                # Note: This blocks the request. For production, use a background task.
                run_pipeline_for_new_r(r_blob_name)
                message = f"Success! Processed {r_file.filename}. The Vector Search index is being rebuilt (this takes time)."
            else:
                qmd_blob_path = generate_qmd_from_r(r_blob_name)
                message = f"Success! Generated documentation for {r_file.filename}"
                qmd_content = bucket.blob(qmd_blob_path).download_as_text()

    qmd_files = list_qmd_files()
    return render_template_string(HTML_TEMPLATE, message=message, qmd_files=qmd_files, qmd_content=qmd_content)

@app.route('/download/<path:filename>')
def download_file(filename):
    client = gcs.Client(project=settings.gcp_project_id)
    bucket = client.bucket(settings.gcs_bucket_name)
    blob = bucket.blob(filename)
    
    data = blob.download_as_bytes()
    return send_file(
        io.BytesIO(data),
        as_attachment=True,
        download_name=os.path.basename(filename),
        mimetype='text/plain'
    )

if __name__ == '__main__':
    # Run on port 8080 for Cloud Shell compatibility
    app.run(host='0.0.0.0', port=8080, debug=True)
