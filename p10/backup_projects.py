import socket
from datetime import datetime
import dataiku

MAX_ERROR_LENGTH = 150
S3_FOLDER_NAME = "S3_Bundle_Backup_Path"
BUNDLE_TS_FORMAT = "%Y-%m-%d_%H%M%S"
LOG_TS_FORMAT = "%Y-%m-%d %H:%M:%S"
TARGET_SERVERS = {
    "sd-4c64-tuzr": ("UAT", "SEGU"),
    "sd-2edj-g004": ("UAT", "RISU"),
    "sd-fkub-coxa": ("UAT", "DKUU"),
}

class BackupResult:
    def __init__(self, project, bundle, s3_path, is_new, error=""):
        self.project = project
        self.bundle = bundle
        self.s3_path = s3_path
        self.is_new = is_new
        self.error = error

    def as_row(self):
        status = "X ERROR" if self.error else "✓ UPLOADED"
        default_reason = "New project (folder created)" if self.is_new else "Existing project"
        return [self.project, status, self.bundle, self.s3_path, self.error or default_reason]

# =============================================== Formato

def now():
    return datetime.now().strftime(LOG_TS_FORMAT)

def section(title):
    print(f"\n{'=' * 80}\n{title}\n{'=' * 80}")

def format_table(headers, rows):
    table = [[str(cell) for cell in row] for row in [headers, *rows]]
    widths = [max(map(len, column)) for column in zip(*table)]
    lines = [" | ".join(c.ljust(w) for c, w in zip(row, widths)) for row in table]
    lines.insert(1, "-+-".join("-" * w for w in widths))
    return "\n".join(lines)

# =============================================== Entorno

def detect_server():
    hostname = socket.gethostname().lower()
    for ident, (env, nickname) in TARGET_SERVERS.items():
        if ident in hostname:
            return hostname, env, nickname
    raise RuntimeError(f"Hostname not recognized: {hostname}")

def get_client():
    client = dataiku.api_client()
    try:
        client._session.verify = False
    except Exception:
        pass
    return client

# =============================================== Respaldo

def backed_up_projects(folder, prefix):
    paths = (p.lstrip("/") for p in folder.list_paths_in_partition())
    parts = (p[len(prefix):].split("/") for p in paths if p.startswith(prefix))
    return {p[0] for p in parts if len(p) >= 2 and p[-1].endswith(".zip")}

def upload_bundle(project, bundle_id, folder, s3_path):
    # Exporta el bundle, lo sube a S3 y al final limpia
    project.export_bundle(bundle_id)
    stream = None
    try:
        stream = project.get_exported_bundle_archive_stream(bundle_id)
        raw = getattr(stream, "raw", stream)
        try:
            if hasattr(raw, "decode_content"):
                raw.decode_content = True
        except Exception:
            pass
        folder.upload_stream(s3_path, raw)
        print("Uploaded to S3")
    finally:
        cleanup_bundle(project, bundle_id, stream)

def cleanup_bundle(project, bundle_id, stream):
    if stream is not None:
        try:
            stream.close()
        except Exception:
            pass
    try:
        project.delete_exported_bundle(bundle_id)
        print("Deleted bundle from DSS")
    except Exception as e:
        print(f"Could not delete bundle from DSS: {e}")

def backup_project(client, folder, prefix, key, is_new):
    bundle_id = datetime.now().strftime(BUNDLE_TS_FORMAT)
    bundle = f"{bundle_id}.zip"
    s3_path = f"{prefix}{key}/{bundle}"
    print(f"Bundle : {bundle}\nS3 Path: {s3_path}")
    error = ""
    try:
        upload_bundle(client.get_project(key), bundle_id, folder, s3_path)
    except Exception as e:
        error = f"{type(e).__name__}: {str(e)[:MAX_ERROR_LENGTH]}"
        print(f"X ERROR: {error}")

    return BackupResult(key, bundle, s3_path, is_new, error)

def run_backup(client, folder, prefix):
    keys = sorted(client.list_project_keys())
    in_s3 = backed_up_projects(folder, prefix)
    new = set(keys) - in_s3
    orphans = sorted(in_s3 - set(keys))
    print(f"  Projects in DSS           : {len(keys)}")
    print(f"  Projects already in S3    : {len(in_s3)}")
    print(f"  New in DSS (no S3 folder) : {len(new)}")
    print(f"  Orphans in S3 (no DSS)    : {len(orphans)}")
    results = []
    for i, key in enumerate(keys, 1):
        print(f"\n[{i}/{len(keys)}] {key}")
        results.append(backup_project(client, folder, prefix, key, key in new))
    return results, orphans

# =============================================== Reporte

def print_report(results, orphans, hostname, env, nickname):
    section("RESULTS")
    if results:
        headers = ["Project", "Status", "Bundle", "S3 Path", "Reason"]
        print(format_table(headers, [r.as_row() for r in results]))
    else:
        print("No projects processed.")
    if orphans:
        print("\nOrphan S3 folders (no matching DSS project, not modified):")
        for key in orphans:
            print(f"  - {key}")
    uploaded = [r for r in results if not r.error]
    new_count = sum(r.is_new for r in uploaded)
    section("SUMMARY")
    print(format_table(["Metric", "Value"], [
        ["Hostname", hostname],
        ["Environment", env],
        ["Nickname", nickname],
        ["Total Projects", len(results)],
        ["Uploaded", len(uploaded)],
        ["  New in DSS", new_count],
        ["  Existing in S3", len(uploaded) - new_count],
        ["Errors", len(results) - len(uploaded)],
        ["Orphan S3 folders", len(orphans)],
    ]))

def main():
    section("PROJECT BACKUP TO S3")
    print(f"Started: {now()}\n")
    hostname, env, nickname = detect_server()
    print(f"Hostname: {hostname}")
    print(f"Target  : {env}/{nickname}\n")
    client = get_client()
    folder = dataiku.Folder(S3_FOLDER_NAME)
    print(f"S3 managed folder: {S3_FOLDER_NAME}\n")
    results, orphans = run_backup(client, folder, f"dataiku/{env}/{nickname}/")
    print_report(results, orphans, hostname, env, nickname)
    print(f"\nCompleted: {now()}")

main()