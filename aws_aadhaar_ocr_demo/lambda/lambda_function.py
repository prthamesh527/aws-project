import base64
import json
import os
import re
import uuid
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

REGION = os.environ.get("AWS_REGION", "ap-south-1")
BUCKET = os.environ["UPLOAD_BUCKET"]
TABLE_NAME = os.environ["TABLE_NAME"]
MAX_BYTES = int(os.environ.get("MAX_IMAGE_BYTES", "5242880"))
# Default is privacy-preserving: do not retain original uploads after OCR.
KEEP_ORIGINALS = os.environ.get("KEEP_ORIGINALS", "false").lower() == "true"

s3 = boto3.client("s3", region_name=REGION)
rekognition = boto3.client("rekognition", region_name=REGION)
table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE_NAME)


def response(status, body):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": os.environ.get("ALLOW_ORIGIN", "*"),
            "Access-Control-Allow-Headers": "content-type",
            "Access-Control-Allow-Methods": "OPTIONS,POST",
            "Cache-Control": "no-store",
        },
        "body": json.dumps(body, ensure_ascii=False, default=str),
    }


def parse_body(event):
    body = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8")
    return json.loads(body) if isinstance(body, str) else body


def decode_image(data_url):
    if not isinstance(data_url, str):
        raise ValueError("image must be a Base64 data URL")
    match = re.fullmatch(r"data:image/(png|jpeg|jpg);base64,([A-Za-z0-9+/=\r\n]+)", data_url)
    if not match:
        raise ValueError("Only PNG or JPEG Base64 data URLs are accepted")
    image_bytes = base64.b64decode(match.group(2), validate=True)
    if not image_bytes or len(image_bytes) > MAX_BYTES:
        raise ValueError("Image must be non-empty and no larger than 5 MB")
    return image_bytes, "image/png" if match.group(1) == "png" else "image/jpeg"


def mask_aadhaar(text):
    # Mask any 12-digit sequence; this is a conservative display/storage filter.
    return re.sub(r"(?<!\d)(\d{4})[\s-]?(\d{4})[\s-]?(\d{4})(?!\d)", r"XXXX XXXX \3", text)


def best_effort_fields(lines):
    full_text = "\n".join(lines)
    dob_match = re.search(
        r"(?:DOB|Date of Birth|Birth)\s*[:\-]?\s*(\d{1,2}[/. -]\d{1,2}[/. -]\d{4})",
        full_text, re.I
    ) or re.search(r"\b(\d{2}[/. -]\d{2}[/. -]\d{4})\b", full_text)
    gender_match = re.search(r"\b(MALE|FEMALE|TRANSGENDER)\b", full_text, re.I)
    aadhaar_match = re.search(r"(?<!\d)(?:\d[\s-]*){12}(?!\d)", full_text)
    # Name extraction from general text is inherently unreliable; return blank unless manually reviewed.
    return {
        "nameSuggestion": "",
        "dobSuggestion": dob_match.group(1) if dob_match else "",
        "genderSuggestion": gender_match.group(1).upper() if gender_match else "",
        "aadhaarNumberMasked": mask_aadhaar(aadhaar_match.group(0)) if aadhaar_match else "",
        "reviewRequired": True,
    }


def lambda_handler(event, context):
    method = (event.get("requestContext", {}).get("http", {}).get("method")
              or event.get("httpMethod") or "POST").upper()
    if method == "OPTIONS":
        return response(200, {"ok": True})

    object_key = None
    try:
        payload = parse_body(event)
        image_bytes, content_type = decode_image(payload.get("image"))
        record_id = str(uuid.uuid4())
        object_key = f"temporary/{record_id}.{ 'png' if content_type == 'image/png' else 'jpg' }"

        # S3 is used as a transient staging location for the required workflow.
        s3.put_object(
            Bucket=BUCKET,
            Key=object_key,
            Body=image_bytes,
            ContentType=content_type,
            ServerSideEncryption="AES256",
            Metadata={"purpose": "temporary-ocr-demo"},
        )

        # Rekognition DetectText accepts image bytes directly; S3 is retained in the
        # workflow for demonstration, and the object is deleted after OCR by default.
        detected = rekognition.detect_text(Image={"Bytes": image_bytes})
        lines = [
            item.get("DetectedText", "")
            for item in detected.get("TextDetections", [])
            if item.get("Type") == "LINE" and item.get("DetectedText")
        ]
        # Return masked lines only; do not return/store raw detected text.
        safe_lines = [mask_aadhaar(line) for line in lines]
        fields = best_effort_fields(lines)
        now = datetime.now(timezone.utc).isoformat()

        # Store only minimal, masked metadata. Never persist the original image or raw OCR text.
        table.put_item(Item={
            "recordId": record_id,
            "createdAt": now,
            "textLineCount": len(lines),
            "maskedTextLines": safe_lines[:100],
            "fields": fields,
            "reviewRequired": True,
            "purpose": "demo-text-extraction-not-identity-verification",
        })

        if not KEEP_ORIGINALS:
            s3.delete_object(Bucket=BUCKET, Key=object_key)
            object_key = None

        return response(200, {
            "recordId": record_id,
            "createdAt": now,
            "textLineCount": len(lines),
            "textLines": safe_lines,
            "fields": fields,
            "message": "Text extraction complete. Review all suggestions manually; this is not Aadhaar authenticity verification.",
            "reviewRequired": True,
        })
    except (ValueError, json.JSONDecodeError) as exc:
        return response(400, {"error": "Invalid request", "message": str(exc)})
    except ClientError as exc:
        print("AWS service error:", exc.response.get("Error", {}).get("Code", "Unknown"))
        return response(502, {"error": "AWS service request failed", "message": "Check Lambda CloudWatch logs and IAM permissions."})
    except Exception as exc:
        print("Unhandled error:", repr(exc))
        return response(500, {"error": "Internal server error", "message": "Check Lambda CloudWatch logs."})
    finally:
        # Best-effort cleanup in case processing fails mid-request.
        if object_key and not KEEP_ORIGINALS:
            try:
                s3.delete_object(Bucket=BUCKET, Key=object_key)
            except Exception as cleanup_error:
                print("Cleanup warning:", repr(cleanup_error))
