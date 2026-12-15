import os, yaml


def load() -> dict:
    cfg = {
        "data_dir": os.environ.get("MELLI_DATA", "data"),
        "litellm_url": os.environ.get("LITELLM_URL", "http://127.0.0.1:4000"),
        "litellm_master_key": os.environ.get("LITELLM_MASTER_KEY", ""),
        "internal_token": os.environ.get("MELLI_INTERNAL_TOKEN", ""),
        "admin_password": os.environ.get("MELLI_ADMIN_PASSWORD", ""),
        "ssh_passphrase": os.environ.get("MELLI_SSH_PASSPHRASE", ""),
        "ssh": os.environ.get("MELLI_SSH", "on"),        # F22.7: "off" switches off everything that reaches other machines over SSH/Ansible
        "bind": os.environ.get("MELLI_BIND", "0.0.0.0"),
        "port": int(os.environ.get("MELLI_PORT", "8770")),
        "scan_interval": 60, "health_s": 10, "health_mobile_s": 60, "connect_timeout": 0.3, "parallel": 64,
        "endpoint_url": os.environ.get("MELLI_ENDPOINT_URL", ""),
    }
    path = os.environ.get("MELLI_CONFIG", os.path.join(cfg["data_dir"], "config.yaml"))
    if os.path.exists(path):
        cfg.update(yaml.safe_load(open(path)) or {})
    if os.environ.get("MELLI_SUBNET"):
        cfg["subnet"] = os.environ["MELLI_SUBNET"]
    return cfg
