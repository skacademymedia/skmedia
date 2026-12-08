# V4.3 Live Registry Readback

All calls were read-only Google Sheets API requests using a refreshed token
from the active CCE-named runtime binding. No registry writes were made.

## CCE Media Registry

- Spreadsheet title: `CCE_MEDIA_REGISTRY`
- Tab: `CCE_MEDIA_REGISTRY`
- Header range: 38 columns (`A1:AL1`)
- Nonempty data rows: 0
- Headers: `CONTENT_ID`, `OFFER_ID`, `CONTENT_TYPE`, `STYLE_ID`, `SHOT_ID`,
  `IMAGE_PROMPT`, `IMAGE_LINK`, `VIDEO_PROMPT`, `VIDEO_PROMPT_VERSION`,
  `VIDEO_PROMPT_STATUS`, `VIDEO_PROMPT_CORRECTIONS_DOC`,
  `VIDEO_PROMPT_RETRY_COUNT`, `VIDEO_STATUS`, `VIDEO_LINK`, `VIDEO_VERSION`,
  `VIDEO_PROVIDER`, `VIDEO_MODEL`, `VIDEO_PROVIDER_JOB_ID`,
  `VIDEO_SUBMISSION_REFERENCE`, `VIDEO_REQUEST_HASH`,
  `VIDEO_PROVIDER_OUTPUT_URL`, `VIDEO_PROVIDER_OUTPUT_EXPIRES_AT`,
  `VIDEO_NEXT_CHECK_AT`, `VIDEO_POLL_COUNT`, `VIDEO_PAID_ATTEMPT_COUNT`,
  `VIDEO_RETRY_COUNT`, `VIDEO_CREDITS_RESERVED`, `VIDEO_CREDITS_CONFIRMED`,
  `ERROR_CODE`, `ERROR_MESSAGE`, `LOCKED_BY`, `LOCKED_AT`, `CREATED_AT`,
  `UPDATED_AT`, `IMAGE_REQUEST_REFERENCE`, `IMAGE_REQUEST_HASH`,
  `IMAGE_DISPATCH_STATUS`, `IMAGE_RESULT_RECEIPT_LINK`.

## Posting Engine Content Registry

- Spreadsheet title: `CONTENT_REGISTRY`
- Tab: `Sheet1`
- Header count: 14
- Nonempty data rows: 0
- Headers: `CONTENT_ID`, `PE_ACCOUNT_ID`, `OFFER_ID`, `CONTENT_DATE`,
  `POSTING_TIME`, `CONTENT_NAME`, `MEDIA_LINK`, `CAPTION`, `CTA`, `HASHTAGS`,
  `MUSIC`, `STATUS`, `COMPLETED_AT`, `COMPLETION_EVIDENCE`.
- There is no `STYLE_ID` column. Status enum, date/time types, and an exact
  style/account mapping remain unverified.

These live reads confirm accessible schemas only. They do not establish any
eligible production content, approval semantics, posting activation authority,
or permission to write.
