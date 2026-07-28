# -*- coding: utf-8 -*-
import os
from flask import Flask, request, render_template_string, redirect, url_for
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
</head>
<body class="container mt-5">
    <h2 class="mb-4">Upload R Code for Documentation</h2>
    <form method="post" enctype="multipart/form-data" class="card p-4 shadow-sm">
        <div class="mb-3">
            <label class="form-label">R Source File (.R)</label>
            <input type="file" name="r_file" class="form-control" accept=".R" required>
        </div>
        <div class="mb-3">
            <label class="form-label">Unit Test File (Optional .R)</label>
            <input type="file" name="test_file" class="form-control" accept=".R">
        </div>
        <div class="mb-3 form-check">
            <input type="checkbox" name="run_indexing" class="form-check-input" id="indexCheck">
            <label class="form-check-label" for="indexCheck">Update Vector Search Index (Warning: slow, 30+ mins)</label>
        </div>
        <button type="submit" class="btn btn-primary">Generate .qmd Documentation</button>
    </form>
    
    {% if message %}
    <div class="alert alert-info mt-4">
        {{ message }}
    </div>
    {% endif %}

    <hr class="my-5">
    <h3>Existing Documentation (.qmd files)</h3>
    <ul class="list-group">
    {% for file in qmd_files %}
        <li class="list-group-item">{{ file }}</li>
    {% else %}
        <li class="list-group-item text-muted">No documentation generated yet.</li>
    {% endfor %}
    </ul>
</body>
</html>
"""

@app.route('/', methods=['GET', 'POST'])
def upload_page():
    message = None
    if request.method == 'POST':
        r_file = request.files.get('r_file')
        test_file = request.files.get('test_file')

        if r_file and r_file.filename != '':
            client = gcs.Client(project=settings.gcp_project_id)
            bucket = client.bucket(settings.gcs_bucket_name)

            # 1. Upload R file to GCS
            r_blob_name = f"{_SOURCE_PREFIX}/{r_file.filename}"
            bucket.blob(r_blob_name).upload_from_file(r_file)

            # 2. Upload Test file if provided
            test_blob_name = None
            if test_file and test_file.filename != '':
                test_blob_name = f"{_SOURCE_PREFIX}/{test_file.filename}"
                bucket.blob(test_blob_name).upload_from_file(test_file)

            # 3. Handle Generation and optional Indexing
            run_indexing = request.form.get('run_indexing')
            if run_indexing:
                # Note: This blocks the request. For production, use a background task.
                run_pipeline_for_new_r(r_blob_name, test_blob_name)
                message = f"Success! Processed {r_file.filename}. The Vector Search index is being rebuilt (this takes time)."
            else:
                qmd_blob_path = generate_qmd_from_r(r_blob_name, test_blob_name)
                message = f"Success! Generated documentation for {r_file.filename} at {qmd_blob_path}"

    qmd_files = list_qmd_files()
    return render_template_string(HTML_TEMPLATE, message=message, qmd_files=qmd_files)

if __name__ == '__main__':
    # Run locally on port 5000
    app.run(host='0.0.0.0', port=5001, debug=True)
