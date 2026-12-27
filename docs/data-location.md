# Where the data is processed

This page lists every service that handles data from BeCoMe, what it receives, where it runs, and
how that location was established. It is for the people who use the product and for anyone who
wants to check the claim that BeCoMe keeps data in the European Union. The claim holds for most
services and fails for two, which the page names. The facts were checked on 24 October 2026. The
[privacy notice](https://www.becomify.app/privacy) is the legal statement, and this page gives the
detail behind it.

## Contents

- [Services and regions](#services-and-regions)
- [What leaves the EU](#what-leaves-the-eu)
- [Assistant traces](#assistant-traces)
- [How the regions were checked](#how-the-regions-were-checked)

## Services and regions

Ekaterina Kuzmina is the controller. Each service below processes data on the controller's behalf.

| Service | What it receives | Where | How it was checked | Role |
|---|---|---|---|---|
| OVHcloud AI Endpoints | The assistant's model calls: the question, up to the last 20 messages of the conversation, document excerpts, and the project data, including member names, positions and values, except members who hid their opinions from other members' assistant | EU, France | The API host resolves to an OVH SAS address in its Gravelines network. OVHcloud states that it runs the service in the EU, does not train models on the data and keeps only what billing needs. | Processor |
| Railway: backend, frontend, application database, the assistant's document database, Redis | Everything the application stores. Redis holds sessions, the revocation list, login throttles, rate-limit counters and a short-lived profile cache. Railway also holds the services' logs, including IP addresses, and makes them available for 7 days. | `europe-west4-drams3a`, which Railway lists as EU West, Amsterdam, Netherlands. The services and their data volumes are there, in both environments. | Railway API: the deployment region and the volume region. The log period is Railway's documented one for the Hobby plan, and on 2 November 2026 `railway logs` returned records up to that age and none older. Railway publishes no fixed date for deleting logs, and where it stores them was not checked. | Processor |
| Railway Bucket | Profile photos, stored without embedded metadata | Amsterdam | `railway bucket info` reports the bucket region. Where the storage endpoint itself runs was not checked. | Processor |
| Cloudflare (CDN, DNS, origin lock) | Every request to the site and the API: TLS, cookies, request bodies and photos | The edge nearest the visitor, worldwide. The Free plan has no regional restriction, since Regional Services is an Enterprise add-on. | Zone plan read through the API. The API refused the regional settings for this plan. | Processor |
| Cloudflare Turnstile (bot check on sign-in, registration, password reset and verification resend) | The challenge token, and the user's IP address when the backend knows it, sent to `challenges.cloudflare.com`. The widget runs in the browser and talks to Cloudflare directly. | Widget region `world` | Turnstile widget API | Processor |
| Resend | Recipient address, subject and body of the three emails (verification, password reset, and the notice that somebody tried to register with an address whose account is confirmed), so the links too | Mail is sent from AWS `eu-west-1` (Ireland). Resend states that it stores all account data, including email metadata, logs and API records, in the United States whatever the sending region. | The bounce (MX) record of the sending subdomain points to `feedback-smtp.eu-west-1.amazonses.com`, which follows the domain's sending region. The region setting itself could not be read through the API. Resend documentation for the storage location. | Processor |
| Sentry | Crash reports from the browser and the server, and about one server request in ten as a performance trace | EU region, Frankfurt, Germany. Data is kept for 30 days, which comes with the free Developer plan. | The organization's region URL is `de.sentry.io` and the DSN ingest host is in the `de` region. Sentry documentation maps the EU region to Frankfurt. The plan and its retention were read through the Sentry API on 2 November 2026. | Processor |
| Better Stack | Server logs, including IP addresses | EU data region `eu-central-1a`. Logs are kept for 3 days. | Source settings read through the Better Stack API | Processor |
| LangSmith (LangChain, Inc., a US company) | Assistant traces, only of questions sent while the panel is set to "Method and app": the question, the history, the documents found, the model calls and the answer | EU, GCP `europe-west4` (Netherlands). Traces are kept for 14 days. | The backend uses `eu.api.smith.langchain.com`, and its configuration refuses any other host on a deployed service. The trace tier `shortlived` is 14 days, read through the API. LangSmith documentation maps the EU instance to GCP `europe-west4`. Sign-in data for the EU instance sits in AWS `eu-central-1` (Germany). | Processor |

Profile photos are stored in a private storage bucket at Railway, in Amsterdam, without their
embedded metadata. A page loads them through the application's API and never from the bucket itself.

What the assistant sends to the model and to the trace store is described for users in
[What the assistant sends](user/security.md#what-the-assistant-sends). Why the model provider was
chosen is in [The model provider](assistant.md#the-model-provider).

## What leaves the EU

Two services handle data outside the EU, and a third is a US company that holds data in the EU.

Cloudflare handles each request at the data centre nearest to the visitor. The plan in use does
not keep that inside the EU. The bot check sends the user's IP address and the challenge token to
Cloudflare, and its widget region is `world`.

Resend sends mail from Ireland but keeps its account data, including message metadata and logs, in
the United States. This is Resend's statement about its own storage.

LangChain, Inc. is a US company. It stores the traces in the EU, and it may access them from the
United States under the EU standard contractual clauses in its data processing agreement. The
privacy notice says the same.

## Assistant traces

A question is recorded as a trace in LangSmith only when the assistant panel is set to "Method and
app", which the top of the panel shows. On a project's page the panel can be set to either. While it
is set to a project, no trace of the turn is made: not of the question, the history, the documents found, the project's
data, the model's calls or the answer. The same holds for a turn that fails or is cancelled. The
assistant's modes with tools, which are off on every deploy, record nothing either way, because a
tool may read a project at any moment. The rule leans on the chat panel, which keeps one
conversation per project and one for the general window, so the history of a general
question holds nothing from a project's conversation.

A recorded trace holds the question, the history, the documents found, the model calls and the
answer, or the error of a turn that failed. A name, or
anything else about a project, that somebody types into such a question is recorded.

Earlier, turns about a project were recorded too, and a name mask replaced the
experts' names and positions that it recognised with labels such as `Expert 1`. Those traces are
deleted after 14 days.

## How the regions were checked

Where a live interface exists, the region was read from it: the provider's API, the command-line
tool, or DNS. Where only the provider can say, as with where Resend stores its account data or
what OVHcloud keeps, the provider's own documentation was used. The "How it was checked" column
shows which of the two each row rests on. The facts hold on the date at the top of the page, and a
provider can move a region later.
