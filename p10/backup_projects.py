import dataiku
import socket
from datetime import datetime
from tabulate import tabulate

MAX_ERROR_LENGTH = 150
S3_FOLDER_NAME = "S3_Bundle_Backup_Path"
BUNDLE_TS_FORMAT = "%Y-%m-%d_%H%M%S"

NEW_FLOW_HOST_MAP = {
    # PROD-1
    'sd-7u15-eilw': ('PROD-1', 'DKUF'),
    'sd-mn7t-ccgf': ('PROD-1', 'RISP'),
    'sd-yslj-ri55': ('PROD-1', 'SEGP'),
    # UAT
    'sd-9r2x-8twu': ('UAT', 'BUAU'),
    'sd-fkub-coxa': ('UAT', 'DKUU'),
    'sd-2edj-g004': ('UAT', 'RISU'),
    'sd-4c64-tuzr': ('UAT', 'SEGU'),
    'sd-zqo7-s06c': ('UAT', 'DKUD'),
}


def detect_server():
    hostname = socket.gethostname().lower()
    for ident, (env, nickname) in NEW_FLOW_HOST_MAP.items():
        if ident.lower() in hostname:
            return env, nickname, hostname
    raise RuntimeError(f"Hostname not recognized: {hostname}")


def get_backed_up_projects(s3_folder, env, nickname):
    prefix = f"dataiku/{env}/{nickname}/"
    backed_up = set()
    for path in s3_folder.list_paths_in_partition():
        normalized = path.lstrip('/')
        if not normalized.startswith(prefix):
            continue
        remainder = normalized[len(prefix):]
        parts = remainder.split('/')
        if len(parts) < 2:
            continue
        project_key, filename = parts[0], parts[-1]
        if filename.endswith('.zip'):
            backed_up.add(project_key)
    return backed_up


def run_backup(env, nickname, s3_folder, client):
    prefix = f"dataiku/{env}/{nickname}/"
    existing_projects = get_backed_up_projects(s3_folder, env, nickname)
    project_keys = sorted(client.list_project_keys())
    dss_set = set(project_keys)

    new_projects = sorted(dss_set - existing_projects)
    orphan_projects = sorted(existing_projects - dss_set)

    print(f"  Projects in DSS           : {len(project_keys)}")
    print(f"  Projects already in S3    : {len(existing_projects)}")
    print(f"  New in DSS (no S3 folder) : {len(new_projects)}")
    print(f"  Orphans in S3 (no DSS)    : {len(orphan_projects)}")

    results = []
    stats = {'uploaded': 0, 'errors': 0, 'new': 0, 'existing': 0}

    for idx, pkey in enumerate(project_keys, 1):
        bundle_id = datetime.now().strftime(BUNDLE_TS_FORMAT)
        s3_path = f"{prefix}{pkey}/{bundle_id}.zip"
        is_new = pkey in new_projects
        reason = 'New project (folder created)' if is_new else 'Existing project'

        print(f"\n[{idx}/{len(project_keys)}] {pkey}")
        print(f"  Bundle : {bundle_id}.zip")
        print(f"  S3 Path: {s3_path}")

        project = client.get_project(pkey)
        bundle_created = False
        archive_stream = None

        try:
            project.export_bundle(bundle_id)
            bundle_created = True

            archive_stream = project.get_exported_bundle_archive_stream(bundle_id)
            raw = getattr(archive_stream, 'raw', archive_stream)
            try:
                if hasattr(raw, 'decode_content'):
                    raw.decode_content = True
            except Exception:
                pass

            s3_folder.upload_stream(s3_path, raw)

            results.append({
                'Project': pkey,
                'Status': '✓ UPLOADED',
                'Bundle': f"{bundle_id}.zip",
                'S3 Path': s3_path,
                'Reason': reason,
            })
            stats['uploaded'] += 1
            stats['new' if is_new else 'existing'] += 1
            print("  ✓ Uploaded to S3")

        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:MAX_ERROR_LENGTH]}"
            results.append({
                'Project': pkey,
                'Status': 'X ERROR',
                'Bundle': f"{bundle_id}.zip",
                'S3 Path': s3_path,
                'Reason': err,
            })
            stats['errors'] += 1
            print(f"  X ERROR: {err}")

        finally:
            if archive_stream is not None:
                try:
                    archive_stream.close()
                except Exception:
                    pass
            if bundle_created:
                try:
                    project.delete_exported_bundle(bundle_id)
                    print("  Deleted bundle from DSS")
                except Exception as e:
                    print(f"  WARN Could not delete bundle from DSS: {e}")

    return results, stats, new_projects, orphan_projects


def main():
    print("=" * 80)
    print("PROJECT BACKUP TO S3")
    print("=" * 80)
    print(f"Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")

    env, nickname, hostname = detect_server()
    print(f"Hostname: {hostname}")
    print(f"Target  : {env}/{nickname}\n")

    client = dataiku.api_client()
    try:
        client._session.verify = False
    except Exception:
        pass

    s3_folder = dataiku.Folder(S3_FOLDER_NAME)
    print(f"S3 managed folder: {S3_FOLDER_NAME}\n")

    results, stats, new_projects, orphan_projects = run_backup(
        env, nickname, s3_folder, client
    )

    print("\n" + "=" * 80)
    print("RESULTS")
    print("=" * 80)
    if results:
        print(tabulate(results, headers='keys', tablefmt='grid'))
    else:
        print("No projects processed.")

    if orphan_projects:
        print("\nOrphan S3 folders (no matching DSS project, not modified):")
        for pkey in orphan_projects:
            print(f"  - {pkey}")

    print("\n" + "=" * 80)
    print("SUMMARY")
    print("=" * 80)
    total = stats['uploaded'] + stats['errors']
    summary = [
        ['Hostname', hostname],
        ['Environment', env],
        ['Nickname', nickname],
        ['Total Projects', total],
        ['Uploaded', stats['uploaded']],
        ['  New in DSS', stats['new']],
        ['  Existing in S3', stats['existing']],
        ['Errors', stats['errors']],
        ['Orphan S3 folders', len(orphan_projects)],
    ]
    print(tabulate(summary, headers=['Metric', 'Value'], tablefmt='grid'))
    print(f"\nCompleted: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")


if __name__ == "__main__" or True:
    import urllib3
    urllib3.disable_warnings()
    main()
