# AWS Document Text Extraction Demo (Aadhaar-style sample)

A learning demo with HTML/CSS/JavaScript + API Gateway + Lambda + S3 + Amazon Rekognition DetectText + DynamoDB.

## Important limits and privacy

- This project does **not** verify Aadhaar authenticity, validate an Aadhaar number against UIDAI, or prove a person's identity.
- Amazon Rekognition `DetectText` detects text in an image. It is not a dedicated Aadhaar OCR/verification product, and field suggestions can be wrong.
- Use synthetic/sample documents or documents you are authorized to process. Avoid real Aadhaar data for a class demo.
- Lambda masks 12-digit Aadhaar-like sequences in returned/stored text, stores no raw OCR lines, and deletes the S3 staging object after processing by default. The browser sends the image to your AWS endpoint. This is still sensitive processing; use HTTPS, restrict access, and set a specific CORS origin before real use.
- DynamoDB records are retained until you configure a TTL/cleanup policy. Configure retention, encryption, access logging, and least-privilege access before production.
- `ALLOW_ORIGIN="*"` is for a quick local demo only. Change it to the exact frontend origin before deployment.
- Never put AWS access keys or secret keys in HTML/JavaScript.

## Architecture

Browser -> API Gateway HTTP API -> Lambda -> S3 temporary staging -> Rekognition DetectText -> DynamoDB minimal record -> JSON response -> browser.

The Lambda uses the image bytes for `DetectText`, because Rekognition supports image bytes directly. S3 is used as a transient staging step to match the requested workflow. The object is deleted by default after processing.

## 1. Create AWS resources (region: ap-south-1 / Mumbai)

1. **S3 bucket**: create a globally unique bucket, e.g. `your-unique-document-ocr-demo-123`. Keep Block Public Access ON. Enable default encryption. Do not make the bucket public.
2. **DynamoDB table**: table name `DocumentOcrDemo`; partition key `recordId` (String). On-demand capacity is easiest for a demo. Optional: add TTL later only if you add a numeric TTL attribute.
3. **Lambda**: create function `DocumentOcrDemo` with Python 3.12 (or a currently supported Python runtime), execution role with basic CloudWatch Logs permissions. Upload `lambda/lambda_function.py` as `lambda_function.py`. Handler: `lambda_function.lambda_handler`. Runtime includes boto3.
4. Set Lambda environment variables:
   - `UPLOAD_BUCKET` = your bucket name
   - `TABLE_NAME` = `DocumentOcrDemo`
   - `AWS_REGION` = `ap-south-1`
   - `ALLOW_ORIGIN` = `*` for local demo only; replace with your exact frontend origin
   - `KEEP_ORIGINALS` = `false`
   - `MAX_IMAGE_BYTES` = `5242880`
5. Attach permissions from `iam/lambda-policy-template.json` to the Lambda role after replacing bucket and AWS account ID placeholders. Also retain `AWSLambdaBasicExecutionRole`. This policy only allows Put/Delete in the bucket's `temporary/` prefix, DetectText, and PutItem to the table.
6. Set Lambda timeout to 30 seconds and memory to 256 MB or more. The 5 MB frontend/backend cap is intentional for the demo.
7. **API Gateway**: create an HTTP API. Add `POST /analyze` integration to this Lambda. Enable CORS for your frontend origin, methods `POST, OPTIONS`, header `content-type`. Deploy a stage and copy the invoke URL, including `/analyze` if needed. API Gateway's CORS configuration should be the main CORS control; Lambda also returns CORS headers for simple setups.
8. If using API Gateway payload format 2.0, this Lambda supports it. Configure Lambda proxy integration.
9. Open `frontend/index.html` in a browser or serve it from a local dev server. Paste the API URL into the endpoint box. Choose a sample image, check the authorization checkbox, then click **Extract text from image**.

## 2. Expected request

`POST /analyze` with `Content-Type: application/json`:
```json
{
  "image": "data:image/jpeg;base64,/9j/4AAQSk...",
  "documentType": "demo-document"
}
```

## 3. Example response

```json
{
  "recordId": "generated-uuid",
  "createdAt": "2026-10-13T05:00:00+00:00",
  "textLineCount": 4,
  "textLines": ["GOVERNMENT OF INDIA", "XXXX XXXX 9012"],
  "fields": {
    "nameSuggestion": "",
    "dobSuggestion": "12-08-1998",
    "genderSuggestion": "MALE",
    "aadhaarNumberMasked": "XXXX XXXX 9012",
    "reviewRequired": true
  },
  "message": "Text extraction complete...",
  "reviewRequired": true
}
```

Name suggestion is intentionally blank because generic text detection cannot reliably identify which line is a person's name. For a controlled demo, you may implement a reviewed, document-specific parser, but do not assume the result is correct.

## 4. Test safely

- Start with a fake sample card containing fictional name/date/number.
- Check Lambda CloudWatch logs if API calls fail.
- If browser reports CORS: configure API Gateway CORS with your exact origin and `POST`, `OPTIONS`, `content-type`; redeploy API if needed.
- If `AccessDeniedException`: verify Lambda role policy and resource ARNs.
- If `InvalidS3BucketName` or `NoSuchBucket`: check `UPLOAD_BUCKET` and region.
- If `ResourceNotFoundException`: verify DynamoDB table name/region.
- If image is too large or invalid: use JPEG/PNG under 5 MB.
- The demo stores minimal masked metadata in DynamoDB. Delete test records and resources when finished to avoid ongoing costs.

## 5. Cleanup

Delete the API, Lambda, DynamoDB table, and S3 bucket (empty it first). Check AWS Billing/Cost Explorer. No public S3 access is needed.
