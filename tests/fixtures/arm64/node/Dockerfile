FROM docker.io/library/node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS base

FROM base AS smoke
# OpenSSL and zlib are the native parts that every service of ours uses.
RUN node -e 'const h=require("http"),c=require("crypto"),z=require("zlib"); \
    const s=h.createServer((q,r)=>r.end(z.gzipSync(c.randomBytes(16)))).listen(8080,"127.0.0.1",async()=>{ \
    const r=await fetch("http://127.0.0.1:8080/"); const n=z.gunzipSync(Buffer.from(await r.arrayBuffer())).length; \
    s.close(); process.exit(r.ok&&n===16?0:1)})'
USER 65534
HEALTHCHECK NONE
