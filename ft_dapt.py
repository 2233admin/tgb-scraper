"""领域自适应微调（DAPT）：Qwen2.5-0.5B-Instruct 全参微调，前后各测一次 held-out loss。"""
import json
import random
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

ROOT = Path(__file__).parent
MODEL = ROOT / "models" / "qwen05-instruct"
DATA = ROOT / "data" / "dapt" / "train.jsonl"
OUT = ROOT / "models" / "dapt-qwen05"

tok = AutoTokenizer.from_pretrained(MODEL)
model = AutoModelForCausalLM.from_pretrained(MODEL, torch_dtype=torch.bfloat16)

lines = [json.loads(l)["text"] for l in DATA.read_text(encoding="utf-8").splitlines()]
cut = int(len(lines) * 0.95)
train_texts, eval_texts = lines[:cut], lines[cut:]


def encode(texts):
    return tok(texts, truncation=True, max_length=512, padding=False)["input_ids"]


class DS(torch.utils.data.Dataset):
    def __init__(self, ids):
        self.ids = ids

    def __len__(self):
        return len(self.ids)

    def __getitem__(self, i):
        return {"input_ids": torch.tensor(self.ids[i]), "labels": torch.tensor(self.ids[i])}


train_ds, eval_ds = DS(encode(train_texts)), DS(encode(eval_texts))
PAD = tok.pad_token_id or 0


def collate(batch):
    ids = torch.nn.utils.rnn.pad_sequence([b["input_ids"] for b in batch],
                                          batch_first=True, padding_value=PAD)
    return {"input_ids": ids, "labels": ids}


def loss_of(ds):
    model.eval()
    tot, n = 0.0, 0
    with torch.no_grad():
        for i in range(0, len(ds), 8):
            items = [ds[j] for j in range(i, min(i + 8, len(ds)))]
            ids = collate(items)["input_ids"]
            out = model(input_ids=ids.to(model.device), labels=ids.to(model.device))
            tot += out.loss.item() * ids.shape[0]
            n += ids.shape[0]
    return tot / n


before = loss_of(eval_ds)
print(f"微调前 held-out loss {before:.4f}", flush=True)

dev = model.device
opt = torch.optim.AdamW(model.parameters(), lr=2e-5)
model.train()
for step in range(300):
    items = [train_ds[i] for i in random.sample(range(len(train_ds)), 8)]
    ids = collate(items)["input_ids"].to(dev)
    loss = model(input_ids=ids, labels=ids).loss / 4
    loss.backward()
    if (step + 1) % 4 == 0:
        opt.step()
        opt.zero_grad()
    if (step + 1) % 25 == 0:
        print(f"step {step + 1} loss {loss.item() * 4:.4f}", flush=True)
after = loss_of(eval_ds)
print(f"微调后 held-out loss {after:.4f}  (降 {before - after:+.4f})", flush=True)
model.save_pretrained(str(OUT))
tok.save_pretrained(str(OUT))