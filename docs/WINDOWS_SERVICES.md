# Running PostgreSQL and Redis on Windows (Without Docker)

Tomato Live does **not** require Docker or Docker Desktop. Below are standard Windows-compatible options for running the backing services required by `/health/ready`.

---

## PostgreSQL on Windows

### Option A: Official Windows Installer (EnterpriseDB)
1. Download the PostgreSQL 16 or 17 Windows x86-64 installer from https://www.postgresql.org/download/windows/.
2. Install the PostgreSQL Server and Command Line Tools (note the `postgres` superuser password and port `5432`).
3. Verify the Windows service is running:
   ```powershell
   Get-Service -Name "postgresql*"
   ```
4. Create the database:
   ```powershell
   psql -U postgres -c "CREATE DATABASE tomato_live;"
   ```
5. Update `DATABASE_URL` in `backend\.env` with your local password:
   ```env
   DATABASE_URL=postgresql+psycopg://postgres:<your_password>@localhost:5432/tomato_live
   ```

### Option B: Winget
```powershell
winget install --id PostgreSQL.PostgreSQL.16 -e
```

---

## Redis on Windows

Redis does not publish an official native Windows installer, so use one of these two Docker-free options:

### Option A: Memurai Developer Edition (Native Windows, Redis-compatible)
1. Download Memurai Developer from https://www.memurai.com/get-memurai (free for local development).
2. Install it as a Windows service listening on `127.0.0.1:6379`.
3. Verify connectivity:
   ```powershell
   Get-Service -Name "Memurai"
   memurai-cli ping
   ```
   Expected output: `PONG`.

### Option B: Redis inside WSL2
1. Install WSL2 (Ubuntu) if you already use WSL:
   ```powershell
   wsl --install
   ```
2. Inside Ubuntu:
   ```bash
   sudo apt update && sudo apt install -y redis-server
   sudo service redis-server start
   redis-cli ping
   ```
3. Windows localhost forwarding exposes `redis://localhost:6379/0` directly to `backend\.env`.

---

## Verifying Connectivity Through Tomato Live

Once both services are running, start the backend and probe `/health/ready`:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/ready | ConvertTo-Json -Depth 5
```

- Returns HTTP `200` with `"status": "ready"` when both PostgreSQL and Redis respond.
- Returns HTTP `503` with `"status": "not_ready"` and per-dependency diagnostics if either is stopped or unreachable.
