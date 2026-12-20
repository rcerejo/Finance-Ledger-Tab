# Web frontend rollout

1. Use the Python API as the only authorization boundary. Proxy same-origin
   browser requests to FastAPI, let it set the HTTP-only session cookie,
   send the existing CSRF header for mutations, and isolate frontend data
   caches by signed-in user.
2. Build a responsive shell and real analytical screens. Preserve SQLite
   and Streamlit; add server transaction filters and planning endpoints only
   where the existing API is insufficient.
3. Verify production build and type checks, then exercise two synthetic users
   in desktop/mobile browser sessions against PostgreSQL. Plaid integration
   remains Sandbox-only; live Link requires separately configured credentials.
