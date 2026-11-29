# Brainiax streaming MVP

Responsive, no-build browser prototype for Kenyan film discovery, creator crowdfunding, ad-slot booking, and creator/admin workflows.

## Run locally

Open `index.html` in a modern browser. No build tools or package installation are needed. Sample poster artwork uses Unsplash and requires an internet connection. Browser-local demo changes (Watch Later, pending payment records, submitted campaign details, and settings) use `localStorage`.

The homepage contains exactly three discovery sections: **New Releases**, **Trending Local**, and **Supporting Crowdfunding Projects**. Creator Studio and Admin Demo open separate dashboards.

## Features in the browser demo

- Viewer and creator plan selection (daily KES 20, monthly KES 300, creator KES 300/month).
- Kenyan phone-number validation and a simulated STK prompt flow. No payment is sent or collected.
- Campaign pledge amount selection and sample reward tiers. A pledge stays demo-pending and does not change raised totals.
- Creator revenue calculations shown as gross → creator share → platform share: subscriptions 50/50 and advertising 70/30.
- Creator Studio plus a dedicated Admin Demo navigation with dashboard, content review, campaigns/escrow, users/subscriptions, revenue/reconciliation, ad bookings, and platform settings menus.
- Admin sample actions for content approval, milestone review, and user status changes; actions are local-only and never change real accounts or funds.
- Sample campaign milestones, escrow explanation, ad slots, creative form, and local campaign/content submissions.
- Watch Later list persisted in the current browser.
- Phone OTP screen demonstrates validation only; the demo OTP is `123456`. No SMS is sent and no authenticated session is created.
- Sample film preview cards and a funding progress display. The displayed campaign totals and viewership are seeded examples, not live metrics.

## Product feature scope

The target platform is a responsive Kenyan streaming service for viewers, creators, advertisers, and administrators.

- **Viewer experience:** phone-number sign-in with OTP; configurable daily (KES 10–20) and monthly (KES 300) subscriptions; exactly three homepage discovery sections (New Releases, Trending Local ranked by the last seven days, and active crowdfunding projects); funded-by-viewers badges; HLS playback, Watch Later, resume progress, playback/ad impression tracking, and optional offline downloads when supported.
- **Creator studio:** create campaigns with synopsis, goal, deadline, media, and reward tiers; see backers and funding progress; upload films/series with metadata and release dates; configure pre-roll and mid-roll ad inventory with CPM or fixed pricing; view watch-time, subscription, advertising, crowdfunding, and payout reporting with transparent gross-to-net calculations.
- **Crowdfunding controls:** keep pledges separate from subscription revenue in the ledger; hold funds in escrow until the funding goal is met and an administrator approves each milestone tranche; apply a configurable refund or platform-credit policy if the goal is missed.
- **Advertiser tools:** browse and book available slots, submit image/video creative and a click-through URL, prevent overlapping bookings, and track impressions from real playback. Default advertising share is creator 70% / platform 30%.
- **Admin panel:** review submitted content against a Kenya Film Classification Board checklist; approve/reject content and crowdfunding milestones; manage users and subscriptions; reconcile revenue; configure subscription prices, revenue splits, ad commission, and the unmet-goal policy.
- **Revenue defaults:** subscriptions split creator 50% / platform 50%; advertising splits creator 70% / platform 30%. Payout records must retain the gross amount, split calculation, and net amount.
- **Payments:** Safaricom M-Pesa Daraja STK Push as the primary payment method and Paybill as fallback; no card payments. Callback processing must be idempotent and reconcile timeouts, failures, cancellations, and successful transactions before access or funds are updated.

## Implementation TODOs

The following work is required to move from this browser prototype to a production MVP:

- [ ] Choose and scaffold the production frontend (React or Next.js) and API backend (Node.js/Express or Django REST Framework).
- [ ] Add Docker/container configuration, environment-based settings, PostgreSQL schema/migrations, and seeded development data for 2–3 films, one active campaign, and sample ad slots.
- [ ] Implement phone OTP authentication and server-enforced `viewer`, `creator`, `admin`, and `advertiser` roles.
- [ ] Integrate Daraja sandbox STK Push and Paybill fallback; implement secure callback verification, idempotency, timeout/failure/cancellation handling, reconciliation, and end-to-end subscription, pledge, and ad-booking tests.
- [ ] Create separate ledger entries for subscription revenue, ad revenue, pledges, escrow releases, and refunds. Enforce goal/deadline rules and admin-approved milestone tranches on the server.
- [ ] Add subscription lifecycle states (active, expired, grace period), callback-driven activation, expiry enforcement, and authorization middleware for every playback/streaming endpoint.
- [ ] Implement campaign creation and public campaign pages with persisted goals, deadlines, rewards, backer counts, progress, and configurable refunds or platform credits.
- [ ] Implement advertiser campaign/creative APIs, slot availability and double-booking prevention, payment state, scheduling, and playback-backed impression tracking.
- [ ] Add S3-compatible media and thumbnail storage, authenticated uploads, FFmpeg or managed HLS transcoding into multiple renditions, adaptive playback, resume/watch-progress persistence, and optional offline access.
- [ ] Build production dashboards for creator revenue, watch time, campaign escrow, and payout calculations; display the gross → split → net math on each payout record.
- [ ] Complete admin content/KFCB checklist review, campaign milestone review, user/subscription management, reconciliation reports, and audited editable platform settings.
- [ ] Publish OpenAPI/Swagger documentation, creator and admin guides, and an M-Pesa sandbox suite covering subscription, crowdfunding pledge, and ad booking flows end to end.
- [ ] Configure deployment, secrets, monitoring, backups, and production security checks; do not enable real payments before callback and ledger reconciliation are verified.

## Not production-ready

This is a front-end-only prototype, not the requested deployed full-stack service. There is no React application, API server, PostgreSQL database, OpenAPI spec, real authentication, Daraja integration, callback reconciliation, ledger, escrow/refund execution, ad scheduling/impression tracking, media upload, HLS transcoding/playback, subscription access enforcement, or production admin authorization. Demo actions are local and must not be used to claim payment, create real balances, release funds, or grant access.

Production deployment requires completing the TODOs above. No credentials or hosting environment were provided, and this workspace currently has no Node.js, npm, or Docker runtime, so the app could not be deployed or the requested end-to-end sandbox suite run here.

Never request or store an M-Pesa PIN.
