"""
fashion_extractor.py

Sends each TikTok cover image through Claude Vision to extract structured
fashion attributes (garment categories + per-garment color, cut, fit, etc.).

Results are written to fashion_attributes.json keyed by image path.
Run is resumable — already-processed images are skipped.

Usage:
    export ANTHROPIC_API_KEY=sk-ant-...
    python fashion_extractor.py
"""

import asyncio
import base64
import json
import re
from pathlib import Path

import anthropic

MODEL = "claude-opus-4-8"
IMAGES_DIR = Path("images")
OUTPUT_FILE = "fashion_attributes.json"
CONCURRENCY = 5  # simultaneous API requests

SYSTEM_PROMPT = """\
You are a fashion analyst. Analyze outfit images and output ONLY valid JSON — no prose, no markdown fences.

Schema:
{
  "scene_notes": "<brief context: full body, partial, multiple outfits, back view, low quality, etc.>",
  "outfits": [
    {
      "tops": [
        {
          "color": "<specific shade, e.g. dusty rose, cobalt blue>",
          "cut": "<e.g. crop, oversized, wrap, fitted, peplum>",
          "fit": "<slim | fitted | relaxed | oversized | baggy>",
          "length": "<cropped | hip-length | tunic | etc.>",
          "pattern": "<solid | floral | striped | plaid | animal print | geometric | abstract>",
          "material": "<denim | linen | silk | cotton | leather | knit | chiffon | etc. if discernible>",
          "style_notes": "<notable details: lace trim, puff sleeves, off-shoulder, etc.>"
        }
      ],
      "bottoms": [ ...same garment object... ],
      "shoes": [ ...same garment object... ],
      "accessories": [ ...same garment object — bags, belts, hats, jewelry, scarves, sunglasses... ]
    }
  ]
}

Rules:
- outfits is an array — one entry per distinct person/outfit visible.
- Include a garment category ONLY if it is visible. Empty array [] if not shown.
- Never invent garments. If shoes are cut off, shoes = [].
- Multiple tops (e.g. jacket over shirt) → multiple objects in tops array.
- Output raw JSON only. No explanation."""


def encode_image(path: Path) -> str:
    return base64.standard_b64encode(path.read_bytes()).decode("utf-8")


def parse_json_response(text: str) -> dict:
    """Extract JSON from the response, stripping any accidental markdown fences."""
    text = text.strip()
    # Strip ```json ... ``` fences if present
    match = re.search(r"```(?:json)?\s*([\s\S]+?)\s*```", text)
    if match:
        text = match.group(1)
    return json.loads(text)


async def extract_attributes(client: anthropic.AsyncAnthropic, sem: asyncio.Semaphore, image_path: Path) -> dict:
    image_data = encode_image(image_path)

    async with sem:
        try:
            async with client.messages.stream(
                model=MODEL,
                max_tokens=4096,
                thinking={"type": "adaptive"},
                system=SYSTEM_PROMPT,
                messages=[{
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": image_data,
                            },
                        },
                        {"type": "text", "text": "Analyze this outfit image and return the JSON."},
                    ],
                }],
            ) as stream:
                message = await stream.get_final_message()

            text = next(b.text for b in message.content if b.type == "text")
            return parse_json_response(text)

        except json.JSONDecodeError as e:
            return {"error": f"JSON parse error: {e}", "scene_notes": "", "outfits": []}
        except Exception as e:
            return {"error": str(e), "scene_notes": "", "outfits": []}


async def main():
    client = anthropic.AsyncAnthropic()
    sem = asyncio.Semaphore(CONCURRENCY)

    image_paths = sorted(IMAGES_DIR.glob("**/*.jpg"))
    print(f"Found {len(image_paths)} images in {IMAGES_DIR}/")

    # Load existing results so the run is resumable
    results: dict = {}
    if Path(OUTPUT_FILE).exists():
        with open(OUTPUT_FILE) as f:
            results = json.load(f)
        print(f"Resuming — {len(results)} already processed")

    to_process = [p for p in image_paths if str(p) not in results]
    if not to_process:
        print("All images already processed.")
        return

    print(f"Processing {len(to_process)} images with concurrency={CONCURRENCY}...\n")
    done_count = len(results)
    total = len(image_paths)
    lock = asyncio.Lock()

    async def process(path: Path):
        nonlocal done_count
        hashtag = path.parent.name
        post_id = path.stem
        attrs = await extract_attributes(client, sem, path)
        attrs["hashtag"] = hashtag
        attrs["post_id"] = post_id
        attrs["image_path"] = str(path)

        async with lock:
            results[str(path)] = attrs
            done_count += 1
            outfit_count = len(attrs.get("outfits", []))
            status = f"error: {attrs['error']}" if "error" in attrs else f"{outfit_count} outfit(s)"
            print(f"  [{done_count}/{total}] {hashtag}/{post_id} — {status}")

            # Checkpoint every 10 images
            if done_count % 10 == 0:
                with open(OUTPUT_FILE, "w") as f:
                    json.dump(results, f, indent=2)
                print(f"  Checkpoint saved ({done_count}/{total})")

    await asyncio.gather(*[process(p) for p in to_process])

    with open(OUTPUT_FILE, "w") as f:
        json.dump(results, f, indent=2)

    errors = sum(1 for v in results.values() if "error" in v)
    print(f"\nDone. {len(results)} images saved to {OUTPUT_FILE} ({errors} errors).")


if __name__ == "__main__":
    asyncio.run(main())
