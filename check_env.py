import importlib

for m in ("torch", "transformers", "peft", "datasets", "trl", "accelerate"):
    try:
        mod = importlib.import_module(m)
        print(m, getattr(mod, "__version__", "?"))
    except Exception:
        print(m, "MISSING")

try:
    import torch
    print("cuda", torch.cuda.is_available(), torch.version.cuda)
except Exception as e:
    print("torch err", e)