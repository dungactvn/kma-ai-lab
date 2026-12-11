"""Optional single-file Python smoke run in a trusted local Docker Linux engine."""
import argparse
import json
import os
import re
import shutil
import subprocess
import threading
import uuid
from pathlib import Path

MAX_CODE = 48000
MAX_OUTPUT = 16384
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")


def create_command(docker, name, image):
    if not IMAGE_ID.fullmatch(image):
        raise ValueError("Chỉ dùng image ID SHA-256 của image Python tin cậy đã có trên máy.")
    return [docker, "create", "--name", name, "--pull=never", "--network=none", "--read-only",
            "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=65534:65534",
            "--memory=128m", "--memory-swap=128m", "--cpus=0.5", "--pids-limit=32",
            "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=16m", "--log-driver=none", "-i",
            "--entrypoint=python", image, "-I", "-B", "-"]


def run_file(path, image, timeout):
    docker = shutil.which("docker")
    if not docker:
        raise ValueError("Không tìm thấy Docker trong PATH.")
    if path.suffix.lower() != ".py" or not path.is_file():
        raise ValueError("Chọn một tệp .py để chạy thử.")
    with path.open("rb") as file:
        code = file.read(MAX_CODE+1)
    if not code or len(code) > MAX_CODE:
        raise ValueError("Tệp rỗng hoặc vượt giới hạn 48.000 byte.")
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("DOCKER_HOST", "DOCKER_CONTEXT")}
    name = "kmai-smoke-" + uuid.uuid4().hex
    cmd = create_command(str(Path(docker).resolve()), name, image)
    engine = subprocess.run([cmd[0], "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
                            env=env, capture_output=True, timeout=5, check=False)
    if engine.returncode or not engine.stdout.strip().startswith((b"unix://", b"npipe://")):
        raise ValueError("Chọn Docker context cục bộ dùng Unix socket hoặc Windows named pipe.")
    image_config = subprocess.run([cmd[0], "image", "inspect", image, "--format", "{{.Os}} {{json .Config.Volumes}}"],
                                  env=env, capture_output=True, timeout=5, check=False)
    if image_config.returncode or image_config.stdout.strip() not in (b"linux null", b"linux {}"):
        raise ValueError("Image cục bộ phải là Linux và không khai báo VOLUME tự động.")
    created = False
    try:
        subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=True)
        created = True
        output = bytearray()
        truncated = threading.Event()
        with subprocess.Popen([cmd[0], "start", "-ai", name], env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            def send():
                try:
                    with proc.stdin as stream:
                        stream.write(code)
                except (OSError, ValueError):
                    pass

            def drain():
                for chunk in iter(lambda: proc.stdout.read1(4096), b""):
                    room = MAX_OUTPUT-len(output)
                    output.extend(chunk[:room])
                    if len(chunk) > room:
                        truncated.set()

            writer = threading.Thread(target=send, daemon=True)
            reader = threading.Thread(target=drain, daemon=True)
            writer.start()
            reader.start()
            timed_out = False
            try:
                exit_code = proc.wait(timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                proc.kill()
                proc.wait(5)
                exit_code = None
            reader.join(2)
            writer.join(2)
        return {"status": "timeout" if timed_out else "complete", "exit_code": exit_code,
                "output": bytes(output).decode("utf-8", errors="replace"),
                "output_truncated": truncated.is_set(), "image": image, "timeout_seconds": timeout}
    finally:
        try:
            cleanup = subprocess.run([cmd[0], "rm", "-f", name], env=env, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, timeout=8, check=False)
            if created and cleanup.returncode:
                raise ValueError(f"Không xác nhận dọn được container {name}.")
        except (OSError, subprocess.TimeoutExpired):
            if created:
                raise ValueError(f"Không xác nhận dọn được container {name}.") from None


def main():
    parser = argparse.ArgumentParser(description="Chạy thử một tệp Python trong Docker Linux cục bộ.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--timeout", type=int, default=10, choices=range(1, 31), metavar="1–30")
    args = parser.parse_args()
    try:
        result = run_file(args.file, args.image_id, args.timeout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"KMAI: {exc}\n")
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["exit_code"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
