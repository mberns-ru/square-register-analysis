# Privacy Policy

**Effective December 1, 2026**

Databased ("we", "us") is a student-built sales analytics dashboard for small food and beverage businesses that use
Square. It's available at [squareanalysis.streamlit.app](https://squareanalysis.streamlit.app). This policy explains
what information the app handles, why, and the choices you have.

## The short version

- We collect only what's needed to give you an account and run the dashboard.
- When you're signed in, the sales files you upload, your expenses and your analyst questions are saved to your
  business in our database, keeping only the columns the dashboard needs.
- We don't sell your information, show ads, or use tracking or advertising cookies.
- Each business's data is walled off from every other business's. Only the app's administrators (the team that
  runs Databased) can see every business, to provide support.

## What we collect

**Account information.** When you create an account we store your name, email address and business name. If you
sign up with an email and password, the password is stored only as a secure hash by our authentication provider
(Supabase); we never see it.

**Business membership.** We record which business you belong to and your role (owner, manager or viewer). Members
of your business can see each other's names, email addresses and roles on the Team page.

**Sales files you upload.** When you upload Square transaction and item exports, the app keeps only the columns it
needs to calculate sales, refunds, fees and item performance (amounts, dates and times, item names and categories,
dining option, staff name, refund reason, and Square's own transaction, payment, customer and deposit IDs). It
**discards** columns such as customer names, card brands and card digits as it reads each file. When you're signed
in, the kept columns are saved to your business in our database: each file's rows as received (those columns
only), any rows the app rejected and why, and the cleaned sales and item records the dashboard reads. Uploading
the same month again replaces it. In local mode (no accounts) the data is only held in the app's memory.

**Expenses and analyst questions.** When you're signed in, the expenses you enter are saved to your business, and
each question you ask the AI analyst is logged with its answer, the metric calls behind it and who asked. Members
of your business can see the business's expenses and question log. A receipt image or PDF you attach to an expense
is kept, with that expense, in private storage that only members of your business can open (up to 10 MB each); it is
deleted when the expense is removed.

**Technical information.** Our hosting and authentication providers keep standard logs (such as IP address, browser
type and the time of each sign-in) to operate and secure their services.

## How we use it

We use your information to create and secure your account, show you your business's dashboard, keep each business's
data separate, and fix problems. We don't use it for advertising and we don't sell or rent it to anyone.

## AI features

If the app's operator has turned on an AI model for the analyst, your question and the summary numbers the app
calculates to answer it are sent to that model's provider (Anthropic for Claude, or OpenAI for GPT models,
depending on the model chosen) to generate the answer. If you upload a receipt to the expense
assistant, that image or PDF is sent to Anthropic to read it. Without that feature turned on, the analyst and the
expense assistant run entirely inside the app.

## Who processes your data

We rely on these providers, each under its own privacy terms:

- **Supabase**: database and sign-in (hosted in the United States, AWS us-east-1)
- **Streamlit Community Cloud** (Snowflake): hosts the app
- **Anthropic** and **OpenAI**: the optional AI features described above (only the provider of the model used)

We may also disclose information if the law requires it.

## Cookies

The app only uses the cookies Streamlit needs to work securely. We don't use analytics or advertising cookies. Streamlit Community Cloud may
collect its own usage statistics as described in its policies.

## Security

Connections to the app are encrypted (HTTPS). In the database, row-level security means each signed-in user can read
only the businesses they belong to (app administrators can read every business but not change its sales data or
expenses), and people who aren't signed in can't read anything. No method of storing or
sending data is perfectly secure, so please use a strong password and keep your login to yourself.

## How long we keep it

We keep your account information while your account exists. If you ask us to delete your account, we delete your
profile, your business memberships and any businesses you own, with all of their saved sales data, expenses,
receipts and question log. Saved data otherwise stays until your business is deleted. Provider logs are kept according to those
providers' retention policies.

## Your choices and rights

You can ask us to access, correct or delete your information. Depending on where you live, you may have additional
rights under laws such as the GDPR or CCPA. To make a request, open an issue at
[github.com/mberns-ru/square-register-analysis/issues](https://github.com/mberns-ru/square-register-analysis/issues)
titled "Privacy request". Please don't put personal details in the issue itself; we'll follow up privately.

## Children

Databased is a business tool for adults. It isn't directed to anyone under 18, and we don't knowingly collect
information from children.

## Changes to this policy

If we change this policy, for example when we start saving uploaded sales data to the database, we'll update it
here and change the effective date above. Significant changes will also be noted in the app.

## Contact

Questions about this policy: open an issue at
[github.com/mberns-ru/square-register-analysis/issues](https://github.com/mberns-ru/square-register-analysis/issues).
