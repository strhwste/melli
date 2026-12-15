"""F14 setup via Ansible (ansible-playbook as a subprocess, output streamed). Playbooks are repo files (N15)."""
import asyncio, os, tempfile
import asyncssh
from . import ssh

PLAYBOOKS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "playbooks")
if not os.path.isdir(PLAYBOOKS):
    PLAYBOOKS = "/app/playbooks"
BAUSTEINE = {"opencode_config": "OpenCode auf den Pool-Endpunkt zeigen (ohne Administratorrechte)", "tmux": "tmux installieren (sudo)",
             "ollama": "Ollama installieren und im LAN lauschen lassen (sudo)", "wol": "Wake-on-LAN aktivieren (ethtool + systemd, sudo)",
             "firewall": "Firewall: Inferenz-Ports nur für den Pool-Host (ufw, sudo)", "sleep_sudo": "Enger sudo-Eintrag nur für systemctl suspend (Auto-Schlaf)",
             "tailscale": "Tailscale installieren (Anmeldung danach manuell, sudo)"}
ROOT_BAUSTEINE = {"tmux", "ollama", "wol", "firewall", "sleep_sudo", "tailscale"}


def build_cmd(playbook, ip, user, port, keyfile, known_hosts, endpoint, tags, check, become_file=None):
    cmd = ["ansible-playbook", os.path.join(PLAYBOOKS, playbook), "-i", f"{ip},", "-u", user, "--private-key", keyfile,
           "-e", f"ansible_port={port} pool_endpoint={endpoint} pool_host={endpoint.split('//')[-1].split(':')[0]}",
           "--ssh-common-args", f"-o UserKnownHostsFile={known_hosts} -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes",
           "--tags", ",".join(tags)]
    if check:
        cmd += ["--check", "--diff"]
    if become_file:
        cmd += ["-e", f"@{become_file}"]
    return cmd


async def run(cfg, dev, playbook, tags, check, endpoint, sudo_password=None):
    """async generator of output lines. Raises PermissionError if the SSH host key is not confirmed, ssh.SshDisabled when SSH is off (F22.7)."""
    ssh.require(cfg)
    host, port = dev["last_ip"], int(dev["ssh_port"] or 22)
    key, fp = await ssh.host_fingerprint(host, port)
    if not dev["ssh_host_key"] or dev["ssh_host_key"] != fp:
        raise PermissionError("host key not confirmed")
    bad = [t for t in tags if t not in BAUSTEINE]
    if bad:
        raise ValueError(f"unknown baustein {bad}")
    with tempfile.TemporaryDirectory(dir="/dev/shm" if os.path.isdir("/dev/shm") else None) as tmp:
        os.chmod(tmp, 0o700)
        kf, kh, bf = os.path.join(tmp, "key"), os.path.join(tmp, "known_hosts"), None
        k = asyncssh.read_private_key(ssh.key_path(cfg), cfg.get("ssh_passphrase") or None)
        open(kf, "wb").write(k.export_private_key("openssh")); os.chmod(kf, 0o600)
        open(kh, "w").write(f"{'[' + host + ']:' + str(port) if port != 22 else host} " + key.export_public_key("openssh").decode())
        if sudo_password:                       # F14.5: asked once, only lives in this temp dir for the run, never stored
            import json
            bf = os.path.join(tmp, "become.json"); open(bf, "w").write(json.dumps({"ansible_become_password": sudo_password})); os.chmod(bf, 0o600)
        cmd = build_cmd(playbook, host, dev["ssh_user"], port, kf, kh, endpoint, tags, check, bf)
        env = {**os.environ, "ANSIBLE_NOCOLOR": "1", "ANSIBLE_HOST_KEY_CHECKING": "True", "ANSIBLE_LOCAL_TEMP": tmp, "ANSIBLE_REMOTE_TEMP": "/tmp/.ansible-melli"}
        p = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=env)
        async for line in p.stdout:
            yield line.decode(errors="replace")
        rc = await p.wait()
        yield f"\n[melli] ansible exit code {rc}\n"
