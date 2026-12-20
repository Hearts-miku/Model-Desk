import argparse, json, os, sys, platform, importlib.util, pathlib, site

def module_info(module_name):
    try:
        mod = importlib.import_module(module_name)
        return {
            "name": module_name,
            "version": getattr(mod, "__version__", "unknown"),
            "file": getattr(mod, "__file__", None),
        }
    except Exception as e:
        return {"name": module_name, "error": str(e)}

def cuda_check():
    try:
        import torch
    except Exception as e:
        return {"import_error": str(e)}
    info = {}
    info["cuda_available"] = torch.cuda.is_available()
    if info["cuda_available"]:
        try:
            device = torch.device("cuda")
            info["cuda_version"] = torch.version.cuda
            info["device_name"] = torch.cuda.get_device_name(device)
            info["device_capability"] = torch.cuda.get_device_capability(device)
            if hasattr(torch.cuda, "get_arch_list"):
                info["arch_list"] = torch.cuda.get_arch_list()
        except Exception as e:
            info["cuda_error"] = str(e)
    return info

def dtype_smoke(dtype):
    try:
        import torch
        x = torch.randn(8, 8, dtype=dtype, device="cuda", requires_grad=True)
        y = torch.eye(8, dtype=dtype, device="cuda")
        z = torch.matmul(x, y)
        if not torch.allclose(z, x):
            return False, "matmul result mismatch"
        loss = z.sum()
        loss.backward()
        if not torch.allclose(x.grad, torch.ones_like(x)):
            return False, "gradient mismatch"
        torch.cuda.synchronize()
        return True, None
    except Exception as e:
        return False, str(e)

def main():
    parser = argparse.ArgumentParser(description="Check isolated LoRA‑Studio environment compatibility")
    parser.add_argument("--output", "-o", help="Path to JSON output file (optional)")
    args = parser.parse_args()

    # Set offline env vars for this process only
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"

    report = {}
    # interpreter info
    report["interpreter"] = {
        "executable": sys.executable,
        "version": platform.python_version(),
        "implementation": platform.python_implementation(),
        "platform": sys.platform,
        "machine": platform.machine(),
    }
    # sys.path and site flags
    report["sys_path"] = sys.path
    report["user_site_enabled"] = site.ENABLE_USER_SITE
    report["isolated_flag"] = getattr(sys, "flags").isolated if hasattr(sys, "flags") else None

    # package info
    packages = ["torch", "transformers", "peft", "accelerate"]
    report["packages"] = {pkg: module_info(pkg) for pkg in packages}

    # isolation check: ensure package files reside under env/Lib/site-packages
    base_dir = pathlib.Path(__file__).parent / "env" / "Lib" / "site-packages"
    isolation_pass = True
    isolation_errors = []
    for pkg, info in report["packages"].items():
        if "file" in info and info["file"]:
            pkg_path = pathlib.Path(info["file"]).resolve()
            try:
                pkg_path.relative_to(base_dir.resolve())
            except Exception:
                isolation_pass = False
                isolation_errors.append(f"{pkg} located outside isolated site-packages: {info['file']}")
    report["isolation_pass"] = isolation_pass
    report["isolation_errors"] = isolation_errors

    # API imports (Trainer, TrainingArguments, LoraConfig)
    api_imports_pass = True
    api_errors = []
    try:
        from transformers import Trainer, TrainingArguments
    except Exception as e:
        api_imports_pass = False
        api_errors.append(f"transformers API import error: {e}")
    try:
        from peft import LoraConfig
        # instantiate to verify class works
        LoraConfig(task_type="CAUSAL_LM", r=8, lora_alpha=16)
    except Exception as e:
        api_imports_pass = False
        api_errors.append(f"peft API import/instantiation error: {e}")
    report["api_imports_pass"] = api_imports_pass
    report["api_errors"] = api_errors

    # cuda info
    report["cuda"] = cuda_check()

    # dtype smoke tests
    dtype_results = {}
    try:
        import torch
    except Exception as e:
        torch_import_error = str(e)
    else:
        torch_import_error = None
    for dtype_name in ["float32", "float16", "bfloat16"]:
        if torch_import_error:
            dtype_results[dtype_name] = {"ok": False, "error": f"torch import error: {torch_import_error}"}
        else:
            dtype = getattr(torch, dtype_name)
            ok, err = dtype_smoke(dtype)
            dtype_results[dtype_name] = {"ok": ok, "error": err}
    report["dtype_smoke"] = dtype_results

    # output JSON
    json_output = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(json_output)
    else:
        print(json_output)
    # short summary to stdout regardless of output file
    summary = []
    if not isolation_pass:
        summary.append("Isolation check FAILED")
    if not api_imports_pass:
        summary.append("API imports FAILED")
    if not report["cuda"].get("cuda_available", False):
        summary.append("CUDA unavailable")
    dtype_fail = any(not v["ok"] for v in dtype_results.values())
    if dtype_fail:
        summary.append("dtype smoke FAILED")
    if summary:
        print("Summary:", ", ".join(summary))
    else:
        print("Summary: all checks passed")

    # exit code: non‑zero if any mandatory failure
    mandatory_failed = (
        any('error' in report['packages'][p] for p in packages) or
        not report['cuda'].get('cuda_available', False) or
        not isolation_pass or
        not api_imports_pass or
        dtype_fail
    )
    sys.exit(1 if mandatory_failed else 0)

if __name__ == "__main__":
    main()
