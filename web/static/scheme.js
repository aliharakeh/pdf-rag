// The admin's choice of colors, before the first paint. A file, because the Content-Security-Policy blocks inline scripts.
try { document.querySelector('meta[name="color-scheme"]').content = localStorage.getItem("color-scheme") ?? "light dark"; } catch {}
