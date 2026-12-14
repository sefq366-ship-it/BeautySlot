# BeautySlot build notes

This package is an expanded implementation based on the previously supplied project archive.

## Added in this build
- Master profile endpoint and Mini App form with enabled communication channels.
- Separate per-client contact records for Telegram, MAX, WhatsApp and SMS.
- Appointment reminder scheduling options and a background reminder worker.
- Reminder notifications are sent to the master in Telegram with the prepared message and a channel link; the master sends manually.
- Admin Mini App controls for beta feedback, support inbox/replies, user listing, gift subscription days and promo-code creation.
- Encrypted SQLite backup snapshots with Fernet and optional delivery to configured admins every six hours.
- Additive SQLite migrations for client contact columns.

## Validation performed
- Python syntax compilation passed.
- JavaScript syntax check (`node --check`) passed.
- Existing unit tests passed (2 tests).
- SQLite schema creation and additive client-column migration were checked using the Python standard library.
- HTML IDs referenced by JavaScript were checked; no missing static IDs were found.

## Not validated / not complete
- Dependencies could not be installed in this build environment because outbound package access is unavailable; therefore FastAPI/aiogram runtime and Telegram API end-to-end flows were not executed here.
- No deployment was performed on the user's Bothost account.
- Browser login, full appointment editing/rescheduling/calendar, complete service editing, and some advanced business workflows remain unfinished.
- MAX deeplink behavior depends on a valid user-provided MAX chat link; automatic sending is not implemented.
