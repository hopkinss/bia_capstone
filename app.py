# -*- coding: utf-8 -*-
import os
import io
from flask import Flask, request, render_template_string, redirect, url_for, send_file
from google.cloud import storage as gcs
import vertexai
from google.cloud import aiplatform

# Import your existing logic and settings
from main import (
    settings, generate_qmd_from_r, run_pipeline_for_new_r, list_qmd_files, chat_with_docs, _SOURCE_PREFIX
)

app = Flask(__name__)

# Initialize Vertex AI with Quota Project for local ADC
vertexai.init(project=settings.gcp_project_id, location=settings.gcp_location)
aiplatform.init(project=settings.gcp_project_id, location=settings.gcp_location)

HTML_TEMPLATE = r"""
<!DOCTYPE html>
<html>
<head>
    <title>R Function Documentation Generation Agent</title>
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
<body>
    <nav class="navbar navbar-expand-lg navbar-dark bg-dark mb-4 shadow-sm">
        <div class="container">
            <a class="navbar-brand d-flex align-items-center" href="{{ url_for('upload_page') }}">
                <img src="https://upload.wikimedia.org/wikipedia/commons/0/0b/Pfizer_logo.svg" alt="Pfizer" style="height: 32px;" class="me-2">
                <span class="fw-bold">R Function Documentation Generation Agent</span>
            </a>
            <div class="navbar-nav ms-auto">
                
                <a style="color: aliceblue;" class="nav-link" href="{{ url_for('upload_page') }}"><i style="padding-right: 5px;" class="fa fa-home"></i>Home</a>
                <a style="color: aliceblue;" class="nav-link" href="{{ url_for('chat_page') }}"><i style="padding-right: 5px;" class="fa-solid fa-robot"></i>Chat</a>
                <a style="color: aliceblue;" class="nav-link" href="{{ url_for('about_page') }}"><i style="padding-right: 5px;" class="fa fa-circle-info"></i>About</a>
            </div>
        </div>
    </nav>

    <div class="container">
        <div class="row">
        <div class="col-md-5">
            <form id="gen-form" method="post" enctype="multipart/form-data" class="card p-4 shadow-sm mb-4">
                <div class="mb-3">
                    <label class="form-label"><i class="fa-brands fa-r-project me-2"></i>R Source File (.R)</label>
                    <input type="file" name="r_file" class="form-control" accept=".R" required>
                </div>
                <div class="mb-3 form-check">
                    <input type="checkbox" name="run_indexing" class="form-check-input" id="indexCheck">
                    <label class="form-check-label" for="indexCheck">Update Vector Search Index</label>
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

ABOUT_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>About - R Function Documentation Generation Agent</title>
    <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
</head>
<body>
    <nav class="navbar navbar-expand-lg navbar-dark bg-dark mb-4 shadow-sm">
        <div class="container">
            <a class="navbar-brand d-flex align-items-center" href="{{ url_for('upload_page') }}">
                <img src="https://upload.wikimedia.org/wikipedia/commons/0/0b/Pfizer_logo.svg" alt="Pfizer" style="height: 32px;" class="me-2">
                <span class="fw-bold">R Function Documentation Generation Agent</span>
            </a>
            <div class="navbar-nav ms-auto">
                <a style="color: aliceblue;" class="nav-link" href="{{ url_for('upload_page') }}"><i style="padding-right: 5px;" class="fa fa-home"></i>Home</a>
                <a style="color: aliceblue;" class="nav-link" href="{{ url_for('chat_page') }}"><i style="padding-right: 5px;" class="fa-solid fa-robot"></i>Chat</a>
                <a style="color: aliceblue;" class="nav-link active" href="{{ url_for('about_page') }}"><i style="padding-right: 5px;" class="fa fa-circle-info"></i>About</a>
            </div>
        </div>
    </nav>

    <div class="container">
        <div class="card p-5 shadow-sm">
            <h1 class="mb-4"><i class="fa-solid fa-circle-info text-primary me-2"></i>About the Project</h1>
            
            <section class="mb-5">
                <h3><i class="fa-solid fa-gears me-2"></i>Application Design</h3>
                <p>The <strong>R Function Documentation Generation Agent</strong> is designed to bridge the gap between complex R source code and high-quality, standardized technical documentation. By automating the extraction of function logic and translating it into structured formats, we reduce the burden on developers while improving codebase maintainability.</p>
                
                <div class="row mt-4">
                    <div class="col-md-6">
                        <h5>Workflow</h5>
                        <ul class="text-muted">
                            <li><strong>Source Ingestion:</strong> R files are uploaded and stored securely in Google Cloud Storage.</li>
                            <li><strong>AI Documentation:</strong> Gemini 2.5 Flash analyzes the code to generate Description, Parameters, Return Values, and Examples.</li>
                            <li><strong>RAG Integration:</strong> Optional Vector Search allows the agent to retrieve and mimic existing organizational documentation styles.</li>
                        </ul>
                    </div>
                    <div class="col-md-6">
                        <h5>Technologies</h5>
                        <ul class="text-muted">
                            <li><strong>AI Engine:</strong> Vertex AI (Gemini 2.5 Flash)</li>
                            <li><strong>Vector Database:</strong> Vertex AI Vector Search (Matching Engine)</li>
                            <li><strong>Backend:</strong> Python / Flask</li>
                            <li><strong>Infrastructure:</strong> Google Cloud Platform (GCS, AI Platform)</li>
                        </ul>
                    </div>
                </div>
            </section>

            <section class="mb-5">
                <h3><i class="fa-brands fa-github me-2"></i>Source Code</h3>
                <p>The project is open source and available on GitHub. We welcome contributions and feedback.</p>
                <a href="https://github.com/hopkinss/bia_capstone" target="_blank" class="btn btn-outline-dark">
                    <i class="fa-brands fa-github me-2"></i>View Repository on GitHub
                </a>
            </section>

            <section>
                <h3><i class="fa-solid fa-users me-2"></i>The Team</h3>
                <div class="border rounded p-4 bg-light">
                    <div class="row g-4">
                        <div class="col-md-4">
                            <div class="d-flex align-items-center mb-2">
                                <i class="fa-solid fa-user-tie text-secondary me-2 fs-4"></i>
                                <h5 class="mb-0">Aditya Tella</h5>
                            </div>
                            <p class="text-muted mb-1 small">Senior Principal Statistical Programmer</p>
                            <a href="mailto:aditya.tella@pfizer.com" class="small text-decoration-none"><i class="fa-solid fa-envelope me-1"></i>aditya.tella@pfizer.com</a>
                        </div>
                        <div class="col-md-4">
                            <div class="d-flex align-items-center mb-2">
                                <i class="fa-solid fa-user-tie text-secondary me-2 fs-4"></i>
                                <h5 class="mb-0">Shawn Hopkins</h5>
                            </div>
                            <p class="text-muted mb-1 small">Senior Manager, Senior Statistical Data Sciences Lead</p>
                            <a href="mailto:shawn.hopkins@pfizer.com" class="small text-decoration-none"><i class="fa-solid fa-envelope me-1"></i>shawn.hopkins@pfizer.com</a>
                        </div>
                        <div class="col-md-4">
                            <div class="d-flex align-items-center mb-2">
                                <i class="fa-solid fa-user-tie text-secondary me-2 fs-4"></i>
                                <h5 class="mb-0">Michael Lantigua</h5>
                            </div>
                            <p class="text-muted mb-1 small">Manager GBS HR Data & Records Retention</p>
                            <a href="mailto:michael.lantigua@pfizer.com" class="small text-decoration-none"><i class="fa-solid fa-envelope me-1"></i>michael.lantigua@pfizer.com</a>
                        </div>
                    </div>
                </div>
            </section>
        </div>
    </div>
</body>
</html>
"""

CHAT_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Chat - R Function Documentation Generation Agent</title>
    <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/github-markdown-css/5.2.0/github-markdown.min.css">
    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js" defer></script>
    <script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
</head>
<body>
    <nav class="navbar navbar-expand-lg navbar-dark bg-dark mb-4 shadow-sm">
        <div class="container">
            <a class="navbar-brand d-flex align-items-center" href="{{ url_for('upload_page') }}">
                <img src="https://upload.wikimedia.org/wikipedia/commons/0/0b/Pfizer_logo.svg" alt="Pfizer" style="height: 32px;" class="me-2">
                <span class="fw-bold">R Function Documentation Generation Agent</span>
            </a>
            <div class="navbar-nav ms-auto">
                <a style="color: aliceblue;" class="nav-link" href="{{ url_for('upload_page') }}"><i style="padding-right: 5px;" class="fa fa-home"></i>Home</a>
                <a style="color: aliceblue;" class="nav-link active" href="{{ url_for('chat_page') }}"><i style="padding-right: 5px;" class="fa-solid fa-robot"></i>Chat</a>
                <a style="color: aliceblue;" class="nav-link" href="{{ url_for('about_page') }}"><i style="padding-right: 5px;" class="fa fa-circle-info"></i>About</a>
            </div>
        </div>
    </nav>

    <div class="container mt-5">
        <div class="row justify-content-center">
            <div class="col-lg-10">
                <div class="card p-4 shadow-sm">
                    <div class="card-body">
                        <h2 class="card-title mb-2"><i class="fa-solid fa-robot text-primary me-2"></i>Chat with Documentation Agent</h2>
                        <p class="card-subtitle mb-4 text-muted">Ask a question about the R documentation set and get a response grounded in the indexed project context.</p>

                        <form method="post" class="mb-4">
                            <div class="mb-3">
                                <label for="question" class="form-label fw-bold">Your Question</label>
                                <textarea id="question" name="question" class="form-control" rows="4" placeholder="E.g., 'What does the func_spi_summary function return?'" required>{{ question or '' }}</textarea>
                            </div>
                            <button type="submit" class="btn btn-primary w-100">
                                <i class="fa-solid fa-paper-plane me-2"></i>Submit Question
                            </button>
                        </form>

                        {% if answer %}
                        <hr class="my-4">
                        <section>
                            <h4 class="mb-3"><i class="fa-solid fa-comment-dots text-success me-2"></i>Agent's Response</h4>
                            <div class="border rounded p-4 bg-light markdown-body" id="chat-response">
                                <!-- Answer will be rendered here by script -->
                            </div>
                        </section>
                        {% endif %}
                    </div>
                </div>
            </div>
        </div>
    </div>

    {% if answer %}
    <script>
        const answerText = {{ answer|tojson }};
        document.getElementById('chat-response').innerHTML = marked.parse(answerText || '<p class="text-muted">No response generated.</p>');
    </script>
    {% endif %}
</body>
</html>
"""

@app.route('/about')
def about_page():
    return render_template_string(ABOUT_TEMPLATE)

@app.route('/chat', methods=['GET', 'POST'])
def chat_page():
    question = ''
    answer = None

    if request.method == 'POST':
        question = request.form.get('question', '').strip()
        if question:
            answer = chat_with_docs(question)

    return render_template_string(CHAT_TEMPLATE, question=question, answer=answer)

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
