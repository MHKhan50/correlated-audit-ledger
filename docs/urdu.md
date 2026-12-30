# Audit Ledger: Roman Urdu guide

**Masla:** kai AI agents mil kar kaam karte hain, aur har ek ka koi farz hota hai (jaise har refund se pehle approver ki manzoori). Auditor ko dekhna hai ke koi farz chhoota to nahi. Lekin kabhi kabhi logs gum ho jate hain, aur aksar theek usi waqt jab farz chhoota.

**Misaal:** CCTV camera band ho aur usi waqt dukaan se samaan gayab ho. Camera ka band hona khud ek ishara hai.

**Yeh kya karta hai:**

- Har agent ek hash-chained log mein likhta hai; koi line badli ya hatayi jaye to `python audit_cli.py verify` pakar leta hai.
- Heartbeat se pata chalta hai ke kis agent ka log kab chup raha.
- Farz ek chhoti JSON file mein likhe jate hain (`examples_duties.json`).
- Har farz ke liye teen mein se ek jawab: **done**, **skipped**, ya **cannot tell** (log gum tha), sath mein yeh andaza ke farz chhoota hone ka kitna imkaan hai, aur agla qadam: agent se us waqt ka log dobara mangwana.
- OpenTelemetry traces bhi parh leta hai, email, phone, NI number aur CNIC chhupa deta hai, aur purane logs hata kar bhi chain ka seal rakhta hai.

**Chalane ka tareeqa:** `python audit_cli.py demo` se misaal dekhein; apne logs par `python audit_cli.py check LOG.jsonl examples_duties.json --heartbeat 300`.
