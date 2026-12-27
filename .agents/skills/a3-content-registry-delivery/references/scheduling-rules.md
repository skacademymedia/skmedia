# Scheduling rules

Convert each offset-aware verification timestamp to Asia/Kolkata. Use the last verified style's local date as the set completion date. An unexpected Sunday completion requires review.

Count the next two Monday through Saturday days. Monday maps to Wednesday, Tuesday to Thursday, Wednesday to Friday, Thursday to Saturday, Friday to Monday and Saturday to Tuesday.

Assign STYLE_01 through STYLE_04 to 09:00, 12:00, 15:00 and 18:00 IST respectively. Use one date across all four accounts. Count existing records of every status conservatively against the four slots per account. If any account lacks room, search the next eligible date, up to 60 calendar days. Preserve the original target and the allocated date in the receipt.

Existing matching records pin the set to their date. Conflicting dates, invalid dates and exhausted capacity require review. A new allocation in the past requires a backlog decision. Never move an existing record automatically.

The future orchestrator must avoid starting new editing on Sunday. This delivery skill cannot control upstream editing.
