"""
poshmark_extractor.py

Sends each Poshmark jorts listing image through Claude Vision to extract
structured fashion attributes specific to denim shorts.

Reads:   poshmark_listings.json  (from poshmark_scraper.py)
Writes:  poshmark_attributes.json — keyed by listing_id, merged with price data

Run is resumable — already-processed listings are skipped.

Usage:
    export ANTHROPIC_API_KEY=sk-ant-...
    python poshmark_extractor.py
"""

import asyncio
import base64
import json
import re
from pathlib import Path

import anthropic

MODEL       = "claude-opus-4-8"
INPUT_FILE  = "poshmark_listings.json"
OUTPUT_FILE = "poshmark_attributes.json"
IMAGE_DIR   = Path("poshmark_images")
CONCURRENCY = 5

SYSTEM_PROMPT = """\
You are a fashion analyst specializing in denim and vintage clothing.
Analyze this Poshmark listing image of jean shorts (jorts) and return ONLY valid JSON — no prose, no markdown fences.

Schema:
{
  "item_type": "<jorts | cutoffs | bermuda shorts | skirt | other — what is actually shown>",
  "wash": "<light wash | medium wash | dark wash | black | white | acid wash | tie-dye | overdyed | raw/unwashed>",
  "rise": "<high-rise | mid-rise | low-rise | unknown>",
  "cut": "<baggy | wide-leg | straight | slim | skinny | flare | unknown>",
  "length": "<micro | short (mid-thigh) | mid-thigh | above-knee | knee-length | bermuda>",
  "distressing": "<none | light | moderate | heavy — fraying, rips, whiskering>",
  "details": ["<notable features: frayed hem, raw hem, embroidered, patchwork, rhinestones, paint, lace, studded, bleached spots, etc.>"],
  "brand_visible": "<brand name if visible on tag, waistband, or label — else null>",
  "color_family": "<blue | black | white | grey | brown | green | other>",
  "era_aesthetic": "<y2k | 90s | 80s | vintage | contemporary | unknown>",
  "condition_notes": "<visible wear, stains, fading, perfect condition — infer from image>",
  "scene_notes": "<flat lay | on model | hanger | messy background | etc.>"
}

Rules:
- Base every field strictly on what is visible in the image.
- If the image is unclear, too dark, or the item is not jorts, still fill all fields with your best inference and note it in scene_notes.
- Output raw JSON only."""


def encode_image(path: Path) -> tuple[str, str]:
    """Return (base64_data, media_type)."""
    data = base64.standard_b64encode(path.read_bytes()).decode("utf-8")
    suffix = path.suffix.lower()
    media_type = "image/jpeg" if suffix in (".jpg", ".jpeg") else "image/png"
    return data, media_type


def parse_json(text: str) -> dict:
    text = text.strip()
    match = re.search(r"```(?:json)?\s*([\s\S]+?)\s*```", text)
    if match:
        text = match.group(1)
    return json.loads(text)


async def extract_attributes(
    client: anthropic.AsyncAnthropic,
    sem: asyncio.Semaphore,
    image_path: Path,
) -> dict:
    image_data, media_type = encode_image(image_path)

    async with sem:
        try:
            async with client.messages.stream(
                model=MODEL,
                max_tokens=1024,
                thinking={"type": "adaptive"},
                system=SYSTEM_PROMPT,
                messages=[{
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type,
                                "data": image_data,
                            },
                        },
                        {"type": "text", "text": "Analyze this jorts listing image and return the JSON."},
                    ],
                }],
            ) as stream:
                message = await stream.get_final_message()

            text = next(b.text for b in message.content if b.type == "text")
            return parse_json(text)

        except json.JSONDecodeError as e:
            return {"error": f"JSON parse error: {e}"}
        except Exception as e:
            return {"error": str(e)}


async def main():
    if not Path(INPUT_FILE).exists():
        print(f"ERROR: {INPUT_FILE} not found. Run poshmark_scraper.py first.")
        return

    with open(INPUT_FILE) as f:
        listings = json.load(f)

    print(f"Loaded {len(listings)} listings from {INPUT_FILE}")

    # Load existing results for resumability
    results: dict = {}
    if Path(OUTPUT_FILE).exists():
        with open(OUTPUT_FILE) as f:
            results = json.load(f)
        print(f"Resuming — {len(results)} already processed")

    # Only process listings that have a downloaded image and aren't done yet
    to_process = [
        l for l in listings
        if l["listing_id"] not in results
        and l.get("local_image")
        and Path(l["local_image"]).exists()
    ]

    if not to_process:
        print("All available images already processed.")
    else:
        print(f"Processing {len(to_process)} images with concurrency={CONCURRENCY}...\n")

    client = anthropic.AsyncAnthropic()
    sem = asyncio.Semaphore(CONCURRENCY)
    done = len(results)
    total = len(listings)
    lock = asyncio.Lock()

    async def process(listing: dict):
        nonlocal done
        lid = listing["listing_id"]
        attrs = await extract_attributes(client, sem, Path(listing["local_image"]))

        # Merge price + listing metadata with extracted attributes
        record = {
            "listing_id":        lid,
            "title":             listing.get("title", ""),
            "listed_price":      listing.get("listed_price"),
            "original_price":    listing.get("original_price"),
            "size":              listing.get("size", ""),
            "is_sold":           listing.get("is_sold", False),
            "listing_created_at":listing.get("listing_created_at"),
            "image_url":         listing.get("image_url", ""),
            "local_image":       listing.get("local_image", ""),
            **attrs,
        }

        async with lock:
            results[lid] = record
            done += 1
            status = f"error: {attrs['error']}" if "error" in attrs else attrs.get("wash", "?") + " / " + attrs.get("cut", "?")
            print(f"  [{done}/{total}] {lid[:8]}… — {status}")

            if done % 10 == 0:
                with open(OUTPUT_FILE, "w") as f:
                    json.dump(results, f, indent=2)
                print(f"  Checkpoint saved ({done}/{total})")

    await asyncio.gather(*[process(l) for l in to_process])

    with open(OUTPUT_FILE, "w") as f:
        json.dump(results, f, indent=2)

    errors = sum(1 for v in results.values() if "error" in v)
    print(f"\nDone. {len(results)} records in {OUTPUT_FILE} ({errors} errors).")


if __name__ == "__main__":
    asyncio.run(main())