"""Zero-shot re-labelling of detections with CLIP, using a context crop of each one.

The aerial detector has no 'jet ski', 'trailer' or 'seagull' class, so CLIP scores each
crop against text descriptions and the detection takes the best-matching class.

- person / umbrella: probabilities of prompts for the same class are summed.
- vehicle group: each class is scored by its BEST prompt (so a class with more prompts
  isn't favoured), and watercraft vs vehicle vs junk is decided at the coarse level.
"""
import os
from collections import Counter

import torch
from PIL import Image
from transformers import CLIPModel, CLIPProcessor

MODEL_ID = "openai/clip-vit-large-patch14"
CACHE_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "weights", "clip"
)
CONTEXT_SCALE = 1.8  # window around the box, as a multiple of the box size
BATCH_SIZE = 16

RELABEL_PROB = 0.4  # switch to another real class at this probability
REJECT_PROB = 0.6   # dropping a detection needs more certainty

CLASS_GROUP = {
    "person": "person",
    "car": "vehicle",
    "truck": "vehicle",
    "bus": "vehicle",
    "motorcycle": "vehicle",
    "bicycle": "vehicle",
    "boat": "vehicle",
    "umbrella": "umbrella",
}

VEHICLE_SUBTYPES = {"car", "truck", "trailer", "cart"}

# (description, class to store). None = not a real object, drop the detection.
GROUPS = {
    "person": [
        ("an aerial photo of a person on a beach", "person"),
        ("an aerial photo of a person lying on the sand", "person"),
        ("an aerial photo of a person standing in shallow water", "person"),
        ("an aerial photo of a seagull on sand", None),
        ("an aerial photo of a flock of birds", None),
        ("an aerial photo of a dark shadow on sand", None),
        ("an aerial photo of trash, debris or footprints on sand", None),
        ("an aerial photo of beach equipment", None),
    ],
    "vehicle": [
        ("a top-down photo of a car", "car"),
        ("a top-down photo of a white pickup truck", "truck"),
        ("a top-down photo of a pickup truck parked next to jet skis", "truck"),
        ("a top-down photo of an enclosed white cargo trailer", "trailer"),
        ("a top-down photo of a golf cart", "cart"),
        ("a top-down photo of a jet ski", "watercraft"),
        ("a top-down photo of two jet skis on a trailer", "watercraft"),
        ("a top-down photo of a boat on a trailer", "watercraft"),
        ("a top-down photo of a boat covered with a blue tarp", "watercraft"),
        ("a top-down photo of a plain blue tarp on sand", None),
        ("a top-down photo of a stack of white beach lounge chairs", None),
        ("a top-down photo of a picnic table", None),
        ("a top-down photo of a lifeguard tower", None),
    ],
    "umbrella": [
        ("an aerial photo of a beach umbrella", "umbrella"),
        ("an aerial photo of a closed beach umbrella", "umbrella"),
        ("an aerial photo of a dark round shadow on sand", None),
        ("an aerial photo of the shadow of an umbrella on sand", None),
        ("an aerial photo of empty sand", None),
    ],
}


def crop_window(bbox, scale: float = 3.0, min_side: int = 128):
    """Square window (left, top, right, bottom) around a box, with context."""
    x1, y1, x2, y2 = bbox
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    half = max(max(x2 - x1, y2 - y1) * scale / 2, min_side / 2)
    return int(cx - half), int(cy - half), int(cx + half), int(cy + half)


def context_crop(path: str, bbox, scale: float = 3.0, min_side: int = 128) -> Image.Image:
    """The box plus surrounding context (small boxes get a minimum window)."""
    with Image.open(path) as im:
        return im.convert("RGB").crop(crop_window(bbox, scale, min_side))


class Relabeler:
    def __init__(self):
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.processor = CLIPProcessor.from_pretrained(MODEL_ID, cache_dir=CACHE_DIR)
        self.model = (
            CLIPModel.from_pretrained(MODEL_ID, cache_dir=CACHE_DIR)
            .to(self.device)
            .eval()
        )
        print(f"[CLIP] Loaded on {self.device}; batch size={BATCH_SIZE}")

    
    @torch.no_grad()
    def _probs(self, crops, prompts, pool: str):
        """Per crop: {class: probability} (the vehicle group also gets a "sub" entry)."""
        inputs = self.processor(
            text=[text for text, _ in prompts],
            images=crops,
            return_tensors="pt",
            padding=True,
        ).to(self.device)

        logits = self.model(**inputs).logits_per_image  # (crops, prompts)

        if pool == "max":
            return self._hierarchical(logits, prompts)

        # person / umbrella: softmax across prompts, then add up prompts of one class.
        targets = list(dict.fromkeys(t for _, t in prompts))
        columns = {
            t: [i for i, (_, x) in enumerate(prompts) if x == t] for t in targets
        }
        per_prompt = logits.softmax(dim=1)
        probs = torch.stack(
            [per_prompt[:, columns[t]].sum(dim=1) for t in targets], dim=1
        )

        return [dict(zip(targets, row)) for row in probs.cpu().tolist()]

    @staticmethod
    def _hierarchical(logits, prompts):
        """Vehicle group: three equal-footing categories (vehicle / watercraft / junk).

        Each category is scored by its best-matching prompt, so a category with more
        prompts or more subtypes is not favoured. Subtypes are compared only among
        themselves.
        """

        def category(target):
            return "vehicle" if target in VEHICLE_SUBTYPES else target

        def best(targets):
            cols = [i for i, (_, t) in enumerate(prompts) if t in targets]
            return logits[:, cols].max(dim=1).values

        categories = ["vehicle", "watercraft", None]
        coarse = torch.stack(
            [best({t for _, t in prompts if category(t) == c}) for c in categories],
            dim=1,
        ).softmax(dim=1)

        subtypes = sorted(VEHICLE_SUBTYPES)
        sub = torch.stack([best({s}) for s in subtypes], dim=1).softmax(dim=1)

        out = []
        for c_row, s_row in zip(coarse.cpu().tolist(), sub.cpu().tolist()):
            probs = dict(zip(categories, c_row))
            probs["sub"] = dict(zip(subtypes, s_row))
            out.append(probs)

        return out


    
    @staticmethod
    def _decide(group: str, probs: dict, original: str):
        """Returns (new class or None to drop, confident?)."""
        if group == "vehicle":
            kind, p = max(
                (
                    ("vehicle", probs["vehicle"]),
                    ("watercraft", probs["watercraft"]),
                    (None, probs[None]),
                ),
                key=lambda pair: pair[1],
            )

            if kind is None:
                return (None, True) if p >= REJECT_PROB else ("vehicle", False)

            if kind == "watercraft":
                return ("watercraft", True) if p >= RELABEL_PROB else ("vehicle", False)

            subtype = max(probs["sub"], key=probs["sub"].get)
            return (subtype, True) if probs["sub"][subtype] >= RELABEL_PROB else ("vehicle", True)

        best = max(probs, key=probs.get)
        p = probs[best]

        if best is None:
            return (None, True) if p >= REJECT_PROB else (original, False)

        return (best, True) if p >= RELABEL_PROB else (original, False)


    def apply(self, detections: list[dict], paths: dict):
        """Returns (kept detections, Counter of (original class, outcome))."""
        by_group: dict[str, list[int]] = {}
        for i, d in enumerate(detections):
            group = CLASS_GROUP.get(d["cls"])
            if group:
                by_group.setdefault(group, []).append(i)

        decisions: dict[int, tuple] = {}

        for group, indices in by_group.items():
            pool = "max" if group == "vehicle" else "sum"

            for start in range(0, len(indices), BATCH_SIZE):
                chunk = indices[start : start + BATCH_SIZE]
                crops = [
                    context_crop(
                        paths[detections[i]["img_id"]],
                        detections[i]["bbox"],
                        scale=CONTEXT_SCALE,
                    )
                    for i in chunk
                ]

                for i, probs in zip(chunk, self._probs(crops, GROUPS[group], pool)):
                    decisions[i] = self._decide(group, probs, detections[i]["cls"])

            print(f"[CLIP] {group}: {len(indices)} detections classified")

        kept, flows = [], Counter()

        for i, d in enumerate(detections):
            if i not in decisions:
                kept.append(d)
                continue

            new_class, confident = decisions[i]
            original = d["cls"]

            if new_class is None:
                flows[(original, "rejected")] += 1
                continue

            if not confident:
                label = "-> vehicle (unsure)" if new_class == "vehicle" else "kept (unsure)"
            elif new_class == original:
                label = "confirmed"
            else:
                label = f"-> {new_class}"

            d["cls"] = new_class
            flows[(original, label)] += 1
            kept.append(d)

        return kept, flows