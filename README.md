# Brainiax streaming MVP

Responsive, no-build browser prototype for African film discovery, creator crowdfunding, ad-slot booking, and creator/admin workflows.

## Run locally with real user logins

```
python3 server.py            # http://127.0.0.1:8000 (Python 3.9+, no packages needed)
python3 server.py create-admin "Your Name" 0712345678   # prompts for password
```

Accounts (phone number + password, scrypt-hashed) are stored in a local SQLite file `brainiax.db`. Sessions use an HttpOnly, SameSite=Strict cookie, and logins lock for 5 minutes after 5 failed attempts. Use HTTPS behind a reverse proxy (send `X-Forwarded-Proto: https`) in production. Account roles are viewer, filmmaker, advertiser, and investor; admins can only be created from the command line. 
**Payments:** customers pay by M-Pesa Buy Goods to the placeholder till **555555** (change it in Admin → Platform settings), quoting a generated `BRX…` reference, then submit the M-Pesa confirmation code. There is no Daraja integration: an admin matches the code and amount against the till statement and confirms or rejects it under Admin → Revenue & reconciliation. Confirming a subscription activates access (daily 1 day / monthly 30 days); ad-slot payments are recorded the same way. Film-investment interest stays non-binding and takes no money.

**Admin dashboard** (sign in with the Administrator account type): live user/subscription/payment stats, payment review, user suspend/restore, revenue split reconciliation, editable server-side settings, and an audit log. Content review, campaign/escrow milestones, and ad-slot inventory panels are still sample/demo UI.

## Run the static prototype only

Open `index.html` in a modern browser. No build tools or package installation are needed. Sample poster artwork uses Unsplash and requires an internet connection. Browser-local demo changes (Watch Later, pending payment records, submitted campaign details, and settings) use `localStorage`.

The homepage contains exactly three discovery sections: **New Releases**, **Trending Local**, and **Invest in African Films**. Creator Studio and Admin Demo open separate dashboards.

## Features in the browser demo

- Phone-based demo sign-up and sign-in for viewers, filmmakers, advertisers, and film investors; choose a role and enter the demo OTP `123456`.
- Role-specific local dashboards for viewing, creator studio, advertiser slots/bookings, and investor interest history. Demo account state is stored in browser `localStorage`.
- Campaigns are presented as proposed film revenue-share investments. Demo users can record non-binding interest only; no offer, terms, payment, commitment, or return is set up.
- Campaign funding split demo: investors can target 1–40% of the total project budget; filmmakers/producers cover the remaining 60–99%. This is a funding contribution limit, not a guaranteed return.
- Viewer and creator plan selection (daily KES 20, monthly KES 300, creator KES 300/month).
- Kenyan phone-number validation and an M-Pesa simulated STK prompt flow for the current payment-market demo. No payment is sent or collected; payment support for other African markets is not implemented.
- Sample campaign investment-interest amounts and escrow milestones. Indicated amounts do not change funding totals and are not investments.
- Creator revenue calculations shown as gross → creator share → platform share: subscriptions 50/50 and advertising 70/30.
- Creator Studio plus a dedicated Admin Demo navigation with dashboard, content review, campaigns/escrow, users/subscriptions, revenue/reconciliation, ad bookings, and platform settings menus.
- Admin sample actions for content approval, milestone review, and user status changes; actions are local-only and never change real accounts or funds.
- Sample campaign milestones, escrow explanation, ad slots, creative form, and local campaign/content submissions.
- Watch Later list persisted in the current browser.
- Sign-up/sign-in and role-specific views are frontend-only, stored in the browser, and do not provide secure authentication. No database or backend has been added. Never use the demo login to protect real accounts or data.
- Sample film preview cards and a funding progress display. The displayed campaign totals and viewership are seeded examples, not live metrics.
- Consistent Brainiax wordmark sizing in the header/footer and a distinct Brainiax AI badge linking to [`brainiax-ai.html`](./brainiax-ai.html), which explains planned future uses. AI tools are not active.
- Creator Studio is gated in the demo to filmmaker-role accounts; viewer pages omit creator profile/contact details. This is only a frontend navigation/privacy boundary, not enforceable authorization.
- Playback is not implemented. The film preview describes planned piracy deterrence: subscription checks, short-lived stream access, encrypted/DRM delivery where supported, session limits, and viewer-specific forensic watermarks.

## Product feature scope

The target platform is a responsive African streaming service for viewers, creators, advertisers, and administrators. The current demo’s payment example remains Kenya-specific (KES, Kenyan phone numbers, and M-Pesa); broader African payment methods and currencies are future work.

- **Viewer experience:** phone-number sign-in with OTP; configurable daily (KES 10–20) and monthly (KES 300) subscriptions; exactly three homepage discovery sections (New Releases, Trending Local ranked by the last seven days, and active film-investment campaigns); investor-funded film badges; HLS playback, Watch Later, resume progress, playback/ad impression tracking, and optional offline downloads when supported. Public viewer screens must not expose filmmaker-only profile, contact, or dashboard details.
- **Creator studio:** create campaigns with synopsis, goal, deadline, media, and proposed investor terms; see investors and funding progress; upload films/series with metadata and release dates; configure pre-roll and mid-roll ad inventory with CPM or fixed pricing; view watch-time, subscription, advertising, crowdfunding, and payout reporting with transparent gross-to-net calculations.
- **Film investment controls:** investors may fund 1–40% of total project budget; filmmakers/producers fund the remaining 60–99%. This is a funding split, not a guaranteed return. Define the investor share of eligible film revenue, how eligible receipts are calculated, the investment term, payout schedule, reporting, and risk disclosures before accepting funds. Keep investment receipts separate from subscription revenue; hold funds in escrow until the funding goal is met and an administrator approves milestone tranches; apply a configurable refund policy if the goal is missed.
- **Advertiser tools:** browse and book available slots, submit image/video creative and a click-through URL, prevent overlapping bookings, and track impressions from real playback. Default advertising share is creator 70% / platform 30%.
- **Admin panel:** review submitted content against a Kenya Film Classification Board checklist; approve/reject content and investment campaign milestones; manage users and subscriptions; reconcile revenue; configure subscription prices, revenue splits, ad commission, and the unmet-goal policy.
- **Revenue defaults:** subscriptions split creator 50% / platform 50%; advertising splits creator 70% / platform 30%. Payout records must retain the gross amount, split calculation, and net amount.
- **Payments:** Safaricom M-Pesa Daraja STK Push as the primary payment method and Paybill as fallback; no card payments. Callback processing must be idempotent and reconcile timeouts, failures, cancellations, and successful transactions before access or funds are updated.

## Implementation TODOs

The following work is required to move from this browser prototype to a production MVP:

- [ ] Choose and scaffold the production frontend (React or Next.js) and API backend (Node.js/Express or Django REST Framework).
- [ ] Add Docker/container configuration, environment-based settings, PostgreSQL schema/migrations, and seeded development data for 2–3 films, one active campaign, and sample ad slots.
- [ ] Implement phone OTP authentication and server-enforced `viewer`, `creator`, `admin`, and `advertiser` roles.
- [ ] Integrate Daraja sandbox STK Push and Paybill fallback; implement secure callback verification, idempotency, timeout/failure/cancellation handling, reconciliation, and end-to-end subscription, investment, and ad-booking tests.
- [ ] Define and obtain legal review for campaign revenue-share terms: eligible revenue basis, investor allocation, investment duration, payout priority, reporting, risks, refund/termination conditions, and investor agreements.
- [ ] Create separate ledger entries for subscription revenue, ad revenue, film investments, escrow releases, investor revenue-share distributions, and refunds. Enforce goal/deadline rules and admin-approved milestone tranches on the server.
- [ ] Add subscription lifecycle states (active, expired, grace period), callback-driven activation, expiry enforcement, and authorization middleware for every playback/streaming endpoint.
- [ ] Protect streams with authenticated playback authorization, short-lived signed manifests/segments, encrypted storage and DRM/license checks where supported, visible/forensic per-viewer watermarking, concurrent-session limits, and abuse monitoring. These controls deter piracy but cannot eliminate screen capture.
- [ ] Implement campaign creation and public campaign pages with persisted investment terms, goals, deadlines, investor counts, progress, and configurable refunds.
- [ ] Implement advertiser campaign/creative APIs, slot availability and double-booking prevention, payment state, scheduling, and playback-backed impression tracking.
- [ ] Add S3-compatible media and thumbnail storage, authenticated uploads, FFmpeg or managed HLS transcoding into multiple renditions, adaptive playback, resume/watch-progress persistence, and optional offline access.
- [ ] Build production dashboards for creator revenue, watch time, campaign escrow, and payout calculations; display the gross → split → net math on each payout record.
- [ ] Complete admin content/KFCB checklist review, campaign milestone review, user/subscription management, reconciliation reports, and audited editable platform settings.
- [ ] Publish OpenAPI/Swagger documentation, creator, investor, and admin guides, and an M-Pesa sandbox suite covering subscription, film-investment, and ad-booking flows end to end.
- [ ] Configure deployment, secrets, monitoring, backups, and production security checks; do not enable real payments before callback and ledger reconciliation are verified.

## Not production-ready

This is a front-end-only prototype, not the requested deployed full-stack service. There is no React application, API server, PostgreSQL database, OpenAPI spec, real authentication, Daraja integration, callback reconciliation, ledger, escrow/refund execution, ad scheduling/impression tracking, media upload, HLS transcoding/playback, subscription access enforcement, or production admin authorization. Demo actions are local and must not be used to claim payment, create real balances, release funds, or grant access.

Production deployment requires completing the TODOs above. No credentials or hosting environment were provided, and this workspace currently has no Node.js, npm, or Docker runtime, so the app could not be deployed or the requested end-to-end sandbox suite run here.

Investment campaigns may be subject to securities, fundraising, consumer-protection, tax, and other laws in Kenya. Get qualified Kenyan legal and financial advice and finalize the offer documents before soliciting or accepting investment. Never promise a return that is not contractually and legally supported. Never request or store an M-Pesa PIN.

## Dashboards per user type

Each role gets its own workspace, backed by `GET /api/dashboard`:

- **Viewer** – membership status, payment history (with status), saved films.
- **Filmmaker** – plan status, film submissions and investment campaigns with review status. Both go to the admin review queue.
- **Advertiser** – slot booking, bookings and confirmed spend.
- **Film investor** – approved campaigns and non-binding interests (no money is taken).
- **Admin** – users, payments, film and campaign review, ad bookings, settings, audit.

## Streaming, money and compliance

- **Video**: filmmakers upload MP4/WebM (≤ 300 MB) per film; ffmpeg (if installed) transcodes to 720p H.264, otherwise the original is served. `GET /api/films/<id>/stream` supports Range and requires an active subscription (owners and admins excepted). Admins can only approve films whose video is READY.
- **Compliance**: each film needs an age rating, optional KFCB certificate number and a five-item rights/content checklist.
- **Earnings & payouts**: pro-rata by views (subscription pool) and impressions (ad pool) using the admin-set revenue shares. Filmmakers request payouts (min KES 100); an admin sends the money manually and records the M-Pesa code.
- **Investments**: investor money is recorded as held in escrow against an approved campaign, after the investor accepts the versioned terms. The filmmaker defines milestones; an admin releases tranches after reviewing evidence. Refunds are possible until the first release. **The terms text is a draft and must be reviewed by a Kenyan advocate before real use.**
- **Ads**: confirmed bookings are scheduled by date range (no overlap per slot) with a short text creative, shown as pre-roll text; impressions are counted per viewer.
- **Password reset**: the user requests a reset, an admin verifies them by phone and issues a one-time 8-digit code (30 min). CLI fallback: `python3 server.py reset-password <phone>`.

## Tests

```
python3 -m unittest discover -s tests -v
```

## HTTPS deployment

Run behind a reverse proxy; see `deploy/Caddyfile` (automatic HTTPS) and `deploy/brainiax.service` (systemd). The app listens on 127.0.0.1 (`--host`, `--port`), sets `Secure` cookies and HSTS when `X-Forwarded-Proto: https` is forwarded. Back up `BRAINIAX_DB` and `BRAINIAX_MEDIA` regularly.

## Still to build

- M-Pesa Daraja STK push and callback (payments, payouts and refunds are manual today)
- SMS gateway for password reset codes
- Legal review of investment terms; revenue-share distribution to investors
- HLS/adaptive streaming and cloud object storage
