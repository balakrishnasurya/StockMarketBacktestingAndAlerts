@echo off
rem Start the Flask app detached from any agent/job process tree.
rem Used by the reviewer-side case #9 verification run; safe to keep.
cd /d D:\workspace\Stretegy_alert_Upstocks
".\venv\Scripts\python.exe" app.py >> ".backups\server-5000.detached.out.log" 2>> ".backups\server-5000.detached.err.log"
