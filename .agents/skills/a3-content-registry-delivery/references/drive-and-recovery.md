# Delivery and recovery

Use Google Application Default Credentials through the runtime's protected binding. The adapter requests read access for planning and reconciliation. Delivery also requests Sheets write and Drive file access. Existing grants and folder permissions must permit the operations. No token belongs in a skill file.

Run plan first. It reads source records, SEO, the folder and destination. Unverified media links are clearly marked. Reconcile reads current external state and reports missing work without writing to Google.

For delivery, the owner must authorize the exact content, offer, folder and destination. Copy the authorization example outside the package, record the owner reference and expiry, and compute SHA-256 of the input and configuration files. Set single_writer_confirmed only when one writer is operating across all hosts. Verify account and downstream access references in the configuration. Run with `--authorize-live --approval PATH`.

Use the same persistent state path for all attempts. The journal saves preallocated Drive IDs before uploading. Lost upload responses are reconciled by ID and application properties. The same session is queried after a transient chunk error. After a process restart an incomplete transfer may restart under the same preallocated ID. Conflicting or inaccessible files stop delivery.

Registry writes append complete rows. A lost response triggers readback before any retry. Matching rows are preserved, including recognized downstream statuses and completion fields. A later authorized run writes only missing rows. Conflicts require review.

Sheets does not provide atomic uniqueness for independent writers. The local lock protects one state path only. The owner must ensure one writer across hosts and retain the private state directory. After a crash, confirm the previous process has stopped before removing a stale lock file. Keep receipts and source files for recovery.

No sharing permissions are changed. Verify the downstream identity's access separately before live delivery. A folder read alone does not prove upload or downstream access.

The batch entry point accepts an explicit list of sets and processes them sequentially. Each live set needs its own approval. The optional --skip-invalid-inputs flag holds locally invalid sets and continues to the next selected set. External failures stop the batch for reconciliation.
