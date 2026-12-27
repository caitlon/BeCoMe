# The assistant

The assistant answers questions about the BeCoMe method, about your projects and about how to use
the app. It is an AI language model, not a person, and its answers can be wrong. Treat what it says
as a starting point, and check anything that matters on the result page and in this documentation.

## Contents

- [Where to find it](#where-to-find-it)
- [What it can answer](#what-it-can-answer)
- [Limits](#limits)
- [When something goes wrong](#when-something-goes-wrong)
- [What is kept](#what-is-kept)
- [Your data](#your-data)

## Where to find it

Sign in and click the assistant button in the top bar. It is a sparkle icon, and **Assistant**
appears when you hover over it.

On a project's page, both that button and **Explain this result** on the result page open the panel
for the project, and the panel header shows the project's name. Anywhere else in the app the panel
is labelled **Method and app**. It has no project to look at there, so it answers questions about
the method and about using BeCoMe. Moving to another page with the panel open does not change its
scope. Pressing the assistant button or **Explain this result** again does, whether the panel is
open or closed.

## What it can answer

**The method.** How fuzzy opinions work, how the best compromise is computed, what the maximum
error says. These are the questions the pages on this site answer too, so the assistant is mostly a
faster way to the right paragraph.

**Your project.** Its opinions and its result, for example why the confidence is Moderate. The
assistant sees only what you see as a member of that project. Every question you send from a
project's panel carries that project's data, whatever the question is about. [Your data](#your-data)
says what that includes.

**The app.** How to create a project or invite experts. This works without a project selected.

The assistant only reads. It cannot change a project, an opinion or your account.

## Limits

You can send up to 60 messages an hour. When you reach the limit, the assistant says how many
minutes to wait.

An answer can take up to a minute.

In a long conversation, older messages are no longer sent with new questions. At most the last 20
messages go along, and fewer when the answers are long. The panel shows a line where the 20 end. The
assistant stops taking older messages into account, so repeat anything it needs to know.

## When something goes wrong

**Message limit reached.** You have used your 60 messages for this hour. The hour starts with your
first message. Wait the number of minutes the message shows. Once the wait has passed, the minutes
go and **Try again** appears.
Asking many questions within one minute hits a shorter limit, and the error looks the same; then
wait a minute. When no wait time is known, the error says to try again later.

**The assistant is busy.** It is already answering as many questions as it can, for you or for
everyone. You can have two answers running at once, so when several tabs are open, wait for one to
finish. Otherwise try again in a few minutes. There is also an hourly ceiling on all users together.
Once it is reached, the assistant stays busy until that hour is over, and a wait of more than a
minute is named in the message. **Try again** appears once the wait has passed.

**The assistant is temporarily unavailable.** The model, or a service it needs, is not responding.
Outside a project, the same message appears when the assistant is switched off on the server. Try
again in a few minutes.

**This project is not available.** The project was deleted, or you are no longer a member. The
message offers two buttons. **Ask without the project** switches to the **Method and app** panel,
where you can ask again. **Open projects** closes the panel and takes you to your projects list.

**Something went wrong.** Any other error. Try again; if it keeps happening, try later.

**The connection dropped.** The part of the answer that arrived stays on screen. Pressing **Stop**
does the same and marks the answer as stopped. Either way neither the partial answer nor the
question it belonged to is sent with your next question, so repeat what you asked if the follow-up
depends on it. Under an error, **Try again** sends the question once more.

An orange warning under an answer means the assistant wrote numbers it could not match to the
documentation or to your project's data. Do not rely on those numbers until you have found them on
the result page.

## What is kept

The conversation lives in your browser tab. It is not saved to your account or on the server, apart
from the 14-day trace record of a question sent while the panel is set to "Method and app", which
[What the assistant sends](security.md#what-the-assistant-sends) describes. Signing out erases it,
in this tab or in any other tab of the same browser, and leaving or
deleting a project erases that project's conversation. Reloading the tab keeps it. Closing the tab
ends it, but a browser that reopens the tab or restores its windows may bring it back, so sign out on
a shared computer. If the organizer removes you from a project, the tab erases that project's
conversation when you come back to it. It checks at most once in five minutes.

Each project has its own conversation, and the **Method and app** panel has a separate one.
**Clear conversation** erases only the one that is open. A confirmation appears first, because this
cannot be undone.

## Your data

To answer, the assistant sends your question and the data of the open project to an AI model in the
EU. That data includes other members' names, positions and opinions, since the project belongs to
all of them. [What the assistant sends](security.md#what-the-assistant-sends) lists it field by
field, and the [Privacy notice](https://www.becomify.app/privacy) covers how long each part is kept.

If you do not want other members' assistant to show your opinions, turn on **Hide my opinions from
other members' assistant** in your profile. It still shows them to you. The project result is
calculated as before and still includes your opinion.

The switch has three limits. An answer given before you turned it on can still stand in the
conversation of another member, and it goes to the model again with their next question. If no one
else in the project has hidden theirs, your values can be worked out from the result and the other
opinions. The assistant is told not to do that calculation. Other members may also notice that one
opinion is missing.

Do not type sensitive data into the assistant, such as health information or other people's contact
details.

Next: [a worked example](worked-example.md), where the four figures of a result come from a real
panel of thirteen.
