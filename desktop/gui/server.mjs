// Local-only frontend extension proxy. Streaming preserves tmuxy's SSE transport.
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { spawn } from "node:child_process";
const root = path.dirname(fileURLToPath(import.meta.url));
const port = Number(process.env.AGENT_GUI_PORT || 9079),
  backend = Number(process.env.AGENT_GUI_BACKEND || 9078);
const local = new Set([`127.0.0.1:${port}`, `localhost:${port}`]);
http
  .createServer((req, res) => {
    if (
      !local.has(req.headers.host) ||
      (req.headers.origin && !local.has(new URL(req.headers.origin).host)) ||
      req.headers["sec-fetch-site"] === "cross-site"
    ) {
      res.writeHead(403);
      res.end();
      return;
    }
    const url = new URL(req.url, "http://localhost");
    if (url.pathname.startsWith("/agent/")) {
      res.setHeader("Cache-Control", "no-store");
      if (url.pathname === "/agent/ui.js" || url.pathname === "/agent/ui.css") {
        res.setHeader(
          "Content-Type",
          url.pathname.endsWith(".js") ? "text/javascript" : "text/css",
        );
        fs.createReadStream(path.join(root, path.basename(url.pathname))).pipe(
          res,
        );
        return;
      }
      if (
        (url.pathname === "/agent/state" && req.method === "GET") ||
        (url.pathname === "/agent/action" && req.method === "POST")
      ) {
        const p = spawn("python", [
          path.join(root, "bridge.py"),
          url.pathname.endsWith("state") ? "state" : "action",
        ]);
        let out = "";
        p.stdout.on("data", (b) => (out += b));
        p.stderr.on("data", () => {});
        p.on("close", (code) => {
          res.writeHead(code ? 400 : 200, {
            "Content-Type": "application/json",
          });
          res.end(out);
        });
        let size = 0;
        req.on("data", (b) => {
          size += b.length;
          if (size > 16384) {
            p.kill();
            req.destroy();
          } else p.stdin.write(b);
        });
        req.on("end", () => p.stdin.end());
        return;
      }
      res.writeHead(404);
      res.end();
      return;
    }
    const headers = {
      ...req.headers,
      host: `127.0.0.1:${backend}`,
      "accept-encoding": "identity",
    };
    if (headers.origin) headers.origin = `http://127.0.0.1:${backend}`;
    const upstream = http.request(
      {
        host: "127.0.0.1",
        port: backend,
        path: req.url,
        method: req.method,
        headers,
      },
      (r) => {
        const h = { ...r.headers };
        delete h["content-length"];
        if ((r.headers["content-type"] || "").includes("text/html")) {
          let body = "";
          r.on("data", (b) => (body += b));
          r.on("end", () => {
            res.writeHead(r.statusCode, h);
            res.end(
              body.replace(
                "<head>",
                '<head><link rel="stylesheet" href="/agent/ui.css"><script src="/agent/ui.js"></script>',
              ),
            );
          });
        } else {
          res.writeHead(r.statusCode, h);
          r.pipe(res);
        }
      },
    );
    res.on("close", () => upstream.destroy());
    upstream.on("error", () => {
      res.writeHead(502);
      res.end("tmuxy ещё запускается");
    });
    req.pipe(upstream);
  })
  .listen(port, "127.0.0.1");
