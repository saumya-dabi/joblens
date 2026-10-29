from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse

app = FastAPI(title="JobLens", version="1.0.0")

@app.get("/", response_class=HTMLResponse)
def read_root():
    return """
    <!DOCTYPE html>
    <html>
    <head>
        <title>JobLens</title>
        <script src="https://cdn.tailwindcss.com"></script>
    </head>
    <body class="bg-gray-50 text-gray-900 font-sans">
        <div class="max-w-4xl mx-auto py-16 px-4">
            <h1 class="text-4xl font-extrabold tracking-tight text-indigo-600">JobLens</h1>
            <p class="mt-4 text-xl text-gray-600">Every job board, one lens. Ranked by explainable fit.</p>
            <div class="mt-8 bg-white shadow rounded-lg p-6">
                <h2 class="text-2xl font-bold text-gray-800">System Status</h2>
                <p class="mt-2 text-green-600 font-semibold">● Operational (P0 Decision Loop & P1 Foundation Complete)</p>
                <p class="mt-4 text-gray-500">Public URL: <a href="https://getjoblens.vercel.app" class="text-indigo-600 underline" target="_blank">https://getjoblens.vercel.app</a></p>
            </div>
        </div>
    </body>
    </html>
    """

@app.get("/health")
def health():
    return {"status": "ok", "project": "JobLens"}
