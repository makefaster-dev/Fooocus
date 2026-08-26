# based on https://github.com/AUTOMATIC1111/stable-diffusion-webui/blob/v1.6.0/modules/ui_gradio_extensions.py

import os
import gradio as gr
import args_manager

from modules.localization import localization_js


GradioTemplateResponseOriginal = gr.routes.templates.TemplateResponse

modules_path = os.path.dirname(os.path.realpath(__file__))
script_path = os.path.dirname(modules_path)


def webpath(fn):
    if fn.startswith(script_path):
        web_path = os.path.relpath(fn, script_path).replace('\\', '/')
    else:
        web_path = os.path.abspath(fn)

    return f'file={web_path}?{os.path.getmtime(fn)}'


MERGED_JS_FILES = [
    'javascript/script.js',
    'javascript/contextMenus.js',
    'javascript/localization.js',
    'javascript/zoom.js',
    'javascript/edit-attention.js',
    'javascript/viewer.js',
    'javascript/imageviewer.js',
]


def merged_javascript():
    """Concatenate the UI support scripts into one payload.

    Served as a single script, they cost one request on the parser-blocking
    critical path instead of seven tiny HTTP/1.1 round trips.
    """
    parts = []
    for fn in MERGED_JS_FILES:
        full = os.path.join(script_path, fn)
        with open(full, 'r', encoding='utf8') as f:
            parts.append(f.read())
    merged = ';\n'.join(parts)
    try:
        from rjsmin import jsmin
        merged = jsmin(merged)
    except ImportError:
        pass
    return merged


def merged_javascript_mtime():
    return max(os.path.getmtime(os.path.join(script_path, fn)) for fn in MERGED_JS_FILES)


def javascript_html():
    samples_path = webpath(os.path.abspath('./sdxl_styles/samples/fooocus_v2.jpg'))
    head = f'<script type="text/javascript">{localization_js(args_manager.args.language)}</script>\n'
    # `defer` keeps document-order execution (before DOMContentLoaded and long
    # before the app mounts) without blocking the HTML parser on the fetch.
    head += f'<script type="text/javascript" defer src="fooocus-scripts.js?{merged_javascript_mtime()}"></script>\n'
    head += f'<meta name="samples-path" content="{samples_path}">\n'

    if args_manager.args.theme:
        head += f'<script type="text/javascript">set_theme(\"{args_manager.args.theme}\");</script>\n'

    return head


def css_html():
    style_css_path = webpath('css/style.css')
    head = f'<link rel="stylesheet" property="stylesheet" href="{style_css_path}">'
    return head


def boot_shell_html():
    """A static skeleton of the initial UI, painted straight from the document.

    The real prompt panel only appears once the frontend bundle has loaded and
    mounted, which is the last thing the first load waits on. Painting the same
    panel from static HTML gives users the page's key surface immediately; the
    shell removes itself the moment the app mounts.
    """
    # System font stack only: a webfont still loading would render the shell
    # invisible during its font-block period, defeating the early paint.
    font = "font-family:ui-sans-serif,system-ui,-apple-system,sans-serif;"
    return (
        '<div id="fooocus-boot-shell" aria-hidden="true" style="position:fixed;inset:0;z-index:999;'
        'background:#fff;display:flex;flex-direction:column;align-items:center;padding:10px 16px;pointer-events:none;">'
        '<div style="width:100%;max-width:1280px;display:flex;flex-direction:column;gap:10px;">'
        f'<textarea readonly tabindex="-1" placeholder="Type prompt here or paste parameters." style="{font}'
        'width:100%;box-sizing:border-box;height:110px;font-size:17px;color:#9ca3af;'
        'border:1px solid #e5e7eb;border-radius:8px;padding:12px 14px;resize:none;outline:none;background:#fff;'
        'box-shadow:0 1px 2px rgba(0,0,0,.04);"></textarea>'
        '<div style="width:140px;height:44px;border-radius:8px;'
        'background:linear-gradient(90deg,#f97316,#ea580c);display:flex;align-items:center;justify-content:center;">'
        f'<span style="{font}font-size:18px;font-weight:600;color:#fff;">Generate</span>'
        '</div></div></div>'
    )


def boot_shell_removal_js():
    # The shell must outlive gradio's own boot spinner: it is only removed once
    # the real app container is in the DOM (or after a hard timeout).
    return (
        '<script>(function(){'
        'var s=document.getElementById("fooocus-boot-shell");if(!s)return;'
        'var o=null;'
        'function done(){if(s&&s.parentNode){s.parentNode.removeChild(s);}s=null;if(o){o.disconnect();o=null;}}'
        'function ready(){return document.getElementById("positive_prompt");}'
        'if(ready()){done();return;}'
        'o=new MutationObserver(function(){if(ready()){done();}});'
        'o.observe(document.body,{childList:true,subtree:true});'
        'setTimeout(done,30000);'
        '})();</script>'
    )


def enable_response_compression():
    """Serve gzip-compressed responses to clients that accept them.

    Gradio's built-in server sends every response uncompressed; the entry
    document plus the frontend bundles are several megabytes of highly
    compressible text, all on the first-paint critical path.
    """
    create_app_original = gr.routes.App.create_app

    def create_app_with_compression(*args, **kwargs):
        app = create_app_original(*args, **kwargs)
        from starlette.middleware.gzip import GZipMiddleware
        app.add_middleware(GZipMiddleware, minimum_size=1024)

        from starlette.responses import Response
        merged = merged_javascript()

        @app.get('/fooocus-scripts.js')
        def fooocus_scripts():
            return Response(content=merged, media_type='application/javascript')

        return app

    gr.routes.App.create_app = create_app_with_compression


def strip_inline_config(body):
    """Serve the app config from its endpoint instead of inlining it.

    The serialized config is ~95% of the document. Removing it lets the
    document arrive and paint in a fraction of the bytes; the frontend
    falls back to fetching the config endpoint when the inline blob is
    absent. Only done when no localization is active, since the translation
    script reads the inline config directly.
    """
    start = body.find(b'<script>window.gradio_config =')
    if start == -1:
        return body
    end = body.find(b'</script>', start)
    if end == -1:
        return body
    body = body[:start] + body[end + len(b'</script>'):]
    # Start the config download at document parse so app mount does not wait
    # a full round trip after the bundle loads.
    preload = b'<link rel="preload" href="config" as="fetch" crossorigin="anonymous">'
    return body.replace(b'</head>', preload + b'</head>', 1)


def reload_javascript():
    js = javascript_html()
    css = css_html()

    import modules.localization
    has_localization = bool(modules.localization.current_translation)

    shell = boot_shell_html()
    shell_js = boot_shell_removal_js()

    def template_response(*args, **kwargs):
        res = GradioTemplateResponseOriginal(*args, **kwargs)
        res.body = res.body.replace(b'</head>', f'{js}</head>'.encode("utf8"))
        res.body = res.body.replace(b'<gradio-app', f'{shell}<gradio-app'.encode("utf8"), 1)
        res.body = res.body.replace(b'</body>', f'{shell_js}{css}</body>'.encode("utf8"))
        if not has_localization:
            res.body = strip_inline_config(res.body)
        res.init_headers()
        return res

    gr.routes.templates.TemplateResponse = template_response
