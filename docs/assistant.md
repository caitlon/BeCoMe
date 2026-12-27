# How the assistant works

The assistant answers two kinds of questions: how the BeCoMe method works, and what the result of
your own project means. This page explains how an answer is put together, from the documents the
assistant reads to the text that appears in the panel, and why each step is built the way it is.

It is written for anyone who wants to know what happens behind the panel. How to use the assistant
is on [The assistant](user/assistant.md), and what it sends about you and your project is in
[What the assistant sends](user/security.md#what-the-assistant-sends). How to run it on your own
machine is in the
[assistant's README](https://github.com/caitlon/BeCoMe/blob/prod/api/assistant/README.md).

## Contents

- [The path of one question](#the-path-of-one-question)
- [The documents it reads](#the-documents-it-reads)
- [How the documents are cut into passages](#how-the-documents-are-cut-into-passages)
- [How the search finds three passages](#how-the-search-finds-three-passages)
- [What the model sees of your project](#what-the-model-sees-of-your-project)
- [Why the code fetches the data instead of the model](#why-the-code-fetches-the-data-instead-of-the-model)
- [How the answer is written](#how-the-answer-is-written)
- [How citations and numbers are checked](#how-citations-and-numbers-are-checked)
- [How the answer streams](#how-the-answer-streams)
- [Sources on production and on the dev environment](#sources-on-production-and-on-the-dev-environment)
- [How the panel displays an answer](#how-the-panel-displays-an-answer)
- [Limits on use](#limits-on-use)
- [The model provider](#the-model-provider)
- [How the decisions were measured](#how-the-decisions-were-measured)

## The path of one question

The assistant is retrieval-augmented generation: it finds a few passages in its documents, hands
them to a language model together with your question, and asks the model to answer from them
alone. One question takes these steps:

1. The server checks that you are signed in, that the message fits the limits, and that you have
   messages left this hour.
2. If you asked from a project's panel, the server reads that project's data with your own access.
3. If the question is in Czech, a model translates it into English for the search.
4. The search finds the three passages that fit the question best.
5. One call to the language model writes the answer from the passages and the project data, and
   the answer streams to the panel as it is written.
6. When the answer is complete, the server checks its citations and numbers and sends the result
   with the last part of the stream.

The sections below explain these steps and the reasons behind them.

## The documents it reads

Everything the assistant knows about BeCoMe comes from a fixed set of documents, the corpus. It
has two layers.

The **public layer** is in this repository: the pages of this documentation site, the root
`README.md` and the READMEs of the examples, and the help and FAQ texts of the app in English and
Czech. Of these, only files that git tracks are indexed. Three engineering pages are left out on
purpose: the security posture, the environment setup, and the secrets runbook. They cover
infrastructure and security detail rather than the method or the app, and two of them are not
published on this site either. This page is not left out. The assistant can read it, and it can
answer "how do you work?" from it.

The **local layer** holds published works that this repository does not redistribute: the article
that introduced the method, a thesis on the first version of this application, and the papers behind
the flood case study and the aggregation theory. They are copyrighted, so the files stay out of git.
Scanned books without a usable text layer, and pictures in general, are not indexed. Figures are
covered by the text that describes them.

The corpus lives in a separate PostgreSQL database with the pgvector extension, never in the app's
own database. The app's database is migrated on every deploy, and a corpus table that needs schema
rights should not sit next to user data. The running server reads the corpus with a read-only
role. Loading a new corpus is a manual step run by the maintainer. It builds the new collection in a
staging table and swaps it in one transaction, so a failed build leaves the old one in place.

## How the documents are cut into passages

Each document is cut at its headings (`#`, `##`, `###`), and a long section is cut further into
pieces of about 500 characters with a 10% overlap. Every passage keeps its heading path, such as
"How it works > Step 2", which is what a citation shows.

Twenty-two ways of cutting were measured on development questions, and nine of them tied on how
often the right passage was among the first five. Cutting at headings was chosen among the nine
because it is the one that keeps the section name. Cutting where the meaning shifts came last: it
made few large passages and found the right one in about half of the questions. On this page a
passage counts as the right one when it comes from the right document.

Before a passage is indexed, a caption of one or two sentences is put in front of it, together with
the document's title. The caption says what the passage is about in plain English, so a passage that
only makes sense inside its section can still be found. The captions are written once, when the
corpus is prepared, by a larger commercial model than the one that answers. The running server never
calls it.

Captions were the strongest single improvement measured. With them, the right passage was among the
first five for 87% of the development questions instead of 73%. Captions written by a small local
model made the search worse, even when that model saw the whole document. The model that answers
sees each passage's own text, never its caption, so a caption cannot put words into an answer.

## How the search finds three passages

The search runs two methods side by side and merges their rankings.

- **Search by meaning.** Each passage is turned into a vector by `bge-m3`, a multilingual
  embedding model, and the question is compared with those vectors. `bge-m3` was compared with
  `Qwen3-Embedding-0.6B` and `multilingual-e5-large`. `Qwen3-Embedding-0.6B` with its standard
  instruction was slightly better on average, but `bge-m3` reached the best single setups and
  needs no instruction at all. `multilingual-e5-large` found almost none of the Czech questions.
- **Search by words.** BM25 ranks passages by the words they share with the question. It finds
  exact names and terms that the meaning search can miss.

The two rankings are merged by reciprocal rank fusion, which scores a passage by its position in
each list rather than by the raw scores. The merge runs in the app, not in PostgreSQL, because
PostgreSQL has no Czech text-search configuration.

Each list gives its first twelve passages to the merge, and a place in the word list counts a
quarter more than the same place in the meaning list. The word list holds only passages that share a
word with the question. The passage closest in meaning always keeps one of the three places, because
a question asked in other words than the documents shares few words with the right page. These
choices were measured on 35 and 37 questions. The right document is among the three passages for 91%
of the first set instead of 83%, and for 92% of the second instead of 89%. The answers to 45
questions, judged without knowing the setting, showed no difference beyond the noise. More
candidates alone, another weight alone, or a limit on passages from one document did not help both
sets. In the run of 27 December 2026 the right one was among the three for 97% of the first set
and 95% of the second. The figure for the first set leaves out one missed question, whose page was
removed after the run. The second still counts it as a miss.

Most documents are in English, so a word search for a Czech question finds nothing. A Czech question
is therefore translated into English before the search, by a model at temperature 0. The request
says that the text is Czech, because the model otherwise can read "chyba" (an error) as the Polish
word for "perhaps". A question that already reads as English is searched as written. Some labels of
the Czech interface have an English name that a plain translation misses: "Spolehlivost" in the
badges is "Confidence", not "reliability". A question with such a label goes to the translator together
with the English name. On a held-out set of 37 questions, in an earlier measurement with five
candidates a ranking, translation by a small local model raised the share of Czech questions with
the right passage among the first five from 80% to 95%. That small model has no host in the EU, so
the deployed services translate with `Qwen3.5-9B` instead, and with it the present search also puts
it among the first five for 95% of the Czech questions. English questions gained nothing from
translation, so they skip it and save almost half a second.

The search returns three passages. In an earlier measurement, with five candidates a ranking on an
older set of documents, the small local translator put the right one among three passages for 92% of
the held-out questions, against 97% for five. With the deployed translator, the present search puts
it among three passages for 95% of all the held-out questions, and among five for 97%. Giving the
model five passages did not make its answers more complete. It only added claims that the passages
do not support.

No second model reorders the merged passages before the three are picked. One that does was
measured: it improved the meaning search alone, barely changed the combined one, cost half a second
to a second per question and has no host in the EU.

The question is not rewritten in any other way. A made-up answer in its place added nothing in
either setup it was tried on and cost about two seconds per question. Paraphrases of the question
searched beside it did not help either: the right passage was among the first five for 80% of 15
development questions, against 87% for the question alone. The translation gave 93%.

The search uses your latest message on its own. A follow-up such as "and why is that?" is searched
as it stands, without the earlier turns, which is a known limit.

## What the model sees of your project

When you ask from a project's panel, the server reads that project before the model is called: its
name, description and scale, its result, and the opinions. It reads them through the app's own API,
with your access, so it never sees more than you do. It sees less: at most 50 opinions, no addresses
or photos, and no entry of another member who hid theirs from it. The result it reads still counts
the hidden opinions. It makes read-only requests and cannot change anything. A project you cannot
open is refused the same way the app refuses it.

What reaches the model passes a list of allowed fields. Email addresses, account IDs and photos are
dropped. Each opinion carries the expert's name, position and values, and at most 50 opinions are
sent. They are sorted by centroid, the lowest first. A line above them names who gave the lowest
value, the highest value and the widest range, so the model repeats it instead of comparing numbers.
Of more than three experts who share one of these, it gives the count. In each opinion the centroid
comes first, as its value, and then the lower bound, the peak and the upper bound. Of more than 50
opinions, the 25 lowest and the 25 highest are sent, with the number left out between them. The line
on the lowest value, the highest value and the widest range takes in the left-out opinions too, so
it can send the name and the bounds of an expert whose opinion is not in the list. A line above the
list says how the opinions lie on the scale: from where to where they reach and how far that is, or
which groups they fall into and how far apart those are ([How the answer is
written](#how-the-answer-is-written)). A member who hid their opinions from other members'
assistants is left out of the list entirely, though the result still counts them. Names, positions
and descriptions are typed by users, so they are cleaned, shortened, and marked as data that the
model must not follow as instructions. Nobody has checked them, so the model reports them as what
was entered in the project, never as verified facts. The documentation passages and the assistant's
earlier answers in the conversation are marked the same way, as reference text the model must not
follow as instructions. The full list of what is sent is in [What the assistant
sends](user/security.md#what-the-assistant-sends).

Your earlier messages go along with the question, up to the last 20 and about 6,000 characters in
total. The server keeps no conversation history to answer from. The conversation lives in your
browser tab, and a sign-out in any tab of the browser erases it in every open one. A tab opened
again later under another account removes what the earlier account left in it. A question sent
while the panel is set to "Method and app" is also recorded, with its answer, in a trace store in the
EU and kept there for 14 days. While it is set to a project, nothing of the turn is recorded there:
[Assistant traces](data-location.md#assistant-traces) has the rule.

## Why the code fetches the data instead of the model

The assistant has three modes, set on the server, not by the user:

- `workflow`: the code runs the search and reads the project, and the model writes the answer in
  one call. This is the mode in use.
- `agent`: the model decides which tools to call. It can search the documents, list your
  projects, and read a project, its result and its opinions, with at most four tool calls per
  answer.
- `hybrid`: the `workflow` steps without the opinions, and the tools on top.

`workflow` is the only mode whose answers passed the evaluation. On a sealed set of 80 questions,
the `agent` mode delivered about a quarter of the facts that `workflow` did. It often answered that
the documents had nothing on the question, without having searched them. The `hybrid` mode never
called a tool on the development questions, so in practice it behaved like `workflow`. A model of
this size follows a fixed plan better than it makes one.

## How the answer is written

The answer comes from `Qwen3.5-9B`, an open-weight model, at temperature 0, with a limit of 800
tokens. The model's reasoning mode is switched off. With reasoning on, it spent the whole token
budget thinking and returned no visible text. Should a model still write reasoning blocks, the
answer drops all of them, and a reply that ends inside an unfinished block keeps the text before it.

The instructions tell the model to state a fact only when a passage or the project data supports
it, to say so when it does not know, and never to compute a number itself. They also pin three
facts about the method that are easy to misread. One of them is that a small maximum error does
not mean the experts agree: every model tested made that mistake. The instructions also give the
confidence levels, which follow from the maximum error as a share of the scale width: up to 5% is
high and up to 10% is moderate.

Because the model may not compute, the server gives it two numbers beside the result: the difference
between the mean and the median, and the maximum error as a share of the scale. The maximum error is
half of that difference, and without the two numbers the model mixed them up. In 110 questions about
the example project, judged without knowing which version had answered, the answers that did so fell
from 23 to 8.

The same goes for the group as a whole. Asked whether the experts agree or how they are divided, a
model of this size saw two camps where there were none, or miscounted them, so the code counts and
the data says it. A gap between two neighbouring opinions stands out when it is at least 15% of the
scale width and at least twice as wide as every gap that does not. At most half of the gaps can
stand out. The groups on both sides of such a gap are named with their size and their borders, and
without one the line says that no groups can be named. Of two opinions it gives only the distance. A
list that lacks the opinions of some members says so, and that the whole group can look different.
In the `agent` and `hybrid` modes the tool that lists the opinions knows neither the scale nor the
number of experts, so it says none of this. This describes the list and does not measure agreement,
for which the application has no number. The level is passed under the name it has on the page, with
a note that it compares only the mean with the median. On 13 groups (the example project and twelve
invented ones) and ten questions about each, judged without knowing which version had answered, the
answers with something false about the group, or with the level or the error given as the reason,
fell from 50 of 130 to 11.

The answer is in the language of the question. When the server is sure the question is Czech or
English, it adds a line that names the language, because the passages are mostly English and pull
the model towards English. When it is not sure, it adds nothing.

`Qwen3.5-9B` was chosen over the smaller `Qwen3-4B` after both answered the sealed set.
`Qwen3.5-9B` delivered more of the expected facts, and it put a claim not supported by the
passages in 26% of its answers, against 68% for `Qwen3-4B`. On 64 development questions,
`Qwen2.5-7B` and `EuroLLM-9B` did worse than `Qwen3.5-9B` on both counts. On the 52 of those
questions that are about the documentation, putting the whole public documentation into the model's
input instead of three passages was not better either, and it used about 50 times as many tokens.

The measurements also show where the limit lies. On the held-out questions, the search with the
deployed translator puts a passage of the right document in front of the model for 95% of them. On
the separate sealed set, the answers carried 47% of the expected facts. The model that writes the
answer is the weak step, not the search.

## How citations and numbers are checked

The model cites a passage as `[n]`. After the answer is written, the server runs two checks on it,
without calling any model.

- **Citations.** Every `[n]` must point at a passage the model was given. A citation to a passage
  that does not exist fails the check. The check reads more brackets than the panel draws as
  markers, such as `[1, 9]`, `[1-3]`, `[09]`, `[Source 9]` or a `[9]` in code, so the response
  also carries `checks.unknown_citations`: each bracket that names a number with no source, as
  written, once. Wherever the checks read a hyphen (a citation, an ISO date, a name, a unit range, a
  whole price, a run of ordinals, the end of a repeated name), it may also be U+2010 or the
  non-breaking U+2011.
- **Numbers.** Every number in the answer must appear in the passages, in your own messages, or
  among the few constants the instructions pin (the 5% and 10% thresholds and the divisors of the
  formulas). A project number counts only when it is one of the project's calculated or entered
  values: the result, the opinions' values, the scale bounds and the counts the assistant is
  shown. A number that appears only in the project's name, description or unit, or in an
  expert's name or position, does not count (the next point covers a name or a unit the answer
  repeats). A rounded or shortened value counts as found: if the data says 14.19, an answer that
  says 14.2 passes. A list item's own number is not checked. The check reads the answer the way the
  chat panel shows it, and the panel numbers an ordered list itself, from the number its first item
  is written with. An item after the first is numbering when it is written with 1, with the number
  the panel shows there (the first number plus the item's place) or with the number of the item
  before it, so
  `1. a`, `2. b` and `2. c` pass. A list that opens at 5 and goes on with 6 and 7 reports the 5,
  which is its opening number, and not the 6 and the 7, which are where the panel shows them. Any
  other number in a later item is checked: in `1. a`, `2. b` and `42. c` the 42 is reported, because
  the panel shows 3. The first item shows the number it was written with. That number counts as list
  numbering when it is 1, or when it equals the count the last numbering list in the same place
  ended on, or is one more. A place is the pair of how many block quotes and how many list items
  (bullet or ordered) enclose the list, and `.` and `)` lists share a place. The item a list sits in
  does not matter. A list that goes on after a paragraph or a nested list keeps counting. Any other
  opening number, such as a year or a total, is checked, and so is only that number: `3. A` then
  `4. B` reports 3, and a list that opens at 7 does not make a later list that opens at 8 a
  continuation.

  The number a section starts with is read the same way, on one chain of its own for the whole
  answer, which headings and bold titles share. At the start of a paragraph or a heading, `**1.
  Title**`, `**1.** Title`, `***1.*** Title`, `__2.__ Title`, `## 1. Intro` and `### **2.** Method`
  count when the number is 1, or equals the last title number that counted or is one more, and text
  follows the number. A heading may also start with the number of a section, such as `### 1.1 Lower
  bound`, of two or three levels and before a word that is no size, unit or currency (`## 1.1
  million` is a value). It counts when it is all ones, opens a level below the last title number
  that counted, or is one more than it on one level with ones below: `1.2` and `2.1` after `1.1`,
  and not `1.3`. Emphasis counts only when it opens and closes around the number: `**1. Million` and
  `*1. Million` never close, so the number is checked, and a lone `**1.**`, or one that runs into
  punctuation (`**1.**-5`), has no title text. Any other number, such as a lone `**7.** Million`, is
  checked, and so is one that starts a paragraph or a heading of more than 4,000 characters. Such a
  heading, or such a paragraph when it starts with emphasis, also ends the chain of titles. A dotted
  date that starts at a list marker or at a number the check reads is kept whole, so `9. 11. 1989
  padla zeď`, `1. 2. 2027 Kickoff`, `## 12. 3. 2027 Kickoff` and `**12. 3. 2027** zahájení` report
  nothing, as the date does in a sentence. A date, dotted or ISO, has a day up to 31, a month up to
  12 and a year from 1000 to 2199. Digits outside that are numbers to check: `1. 1. 7001` is a list
  inside a list and reports 7001, and so does `on 1. 1. 7001`, along with the 1. Within those bounds
  nothing tells a date from such a list, so `1. 1. 2000` is always a date, also where the panel
  shows a list whose text is 2000. The space after a dot may be a no-break one. The time joined to
  an ISO date goes with it: hours and minutes, with or without seconds and a zone
  (`2027-05-17T10:30:00+02:00`). Anything else after the date is checked: a fraction of a second,
  and a time whose last digits belong to an amount (`2027-05-17T12:50 000`, `2027-05-17T10:50 %`).

  The check reads as text, and so checks, whatever the panel shows as text: a line that joins the
  paragraph above it (`The total is`, then `3. Million` on the next line, because a number other
  than 1 cannot interrupt a paragraph, and a bold `**3.**` right under a list item), a bracketed
  `(3)`, a full-width digit, a number followed by a no-break space, a number in fenced or indented
  code or in an HTML block, and the number of a heading that no title number accounts for. A Czech
  ordinal is not checked either: one or two digits and a dot before one of a fixed list of Czech
  words that follow an ordinal, such as a month ("5. května"), "kroku", "ročník", "století", "st."
  or a superlative such as "nejlepší", and each number of a run joined by a conjunction ("a", "i",
  "až", "nebo", "či" or "do"), a comma or a dash ("11. a 12. hodnota"), up to ten numbers. An
  abbreviation such as "st." counts whatever follows its dot. The same number before any other word
  ("57. million", "12. units") is checked, and a number that opens a list keeps this rule: "5.
  května 2027" at the start of a line reports only 2027, and "5. Million" reports 5. The limit: a
  one- or two-digit number written right before one of those Czech words is not checked, in an
  answer in any language.
- **Numbers from a name or the unit.** The digits of a project name, an expert name or a scale unit
  that this turn's data showed are part of that text, and the answer may repeat it. When it repeats
  one exactly as shown, a number that appears only inside such a repeat is not reported as
  unconfirmed. The repeat has the same case and is a whole word sequence. It is not counted when a
  digit runs into it (a digit right before or after it, or across a space, dot, comma, slash, colon
  or dash) or when a percent sign follows, while trailing punctuation such as "Budget 2027." is
  fine. A unit may also stand right after a value and a space ("14.19 per 1000 people"), except
  where it opens with three digits that the value could take as its thousands ("7 500 CZK" is not a
  repeat of the unit "500 CZK"). A text cut to its limit is matched without its dots, and it needs
  at least 4 characters and a letter; in a unit a currency sign does for the letter ("1000 €"). The
  panel shows such a number on a neutral line of its own instead, "From the project name, not the
  data: 2027", "From an expert's name, not the data: 41" or "From the scale unit, not the data:
  1000", and nothing is hidden: a project named "is 7351" gives the first line when the answer says
  "The best compromise is 7351." A number is shown on such a line only when a text of that kind that
  the answer repeats holds it, so a number next to a name or a unit stays among the unconfirmed
  ones, as does a number that is also written anywhere else in the answer. A number that several
  kinds hold is listed under the first of project name, expert name and unit. A name that starts at
  a list marker ("1. Alpha 500" at the start of a line) is still a repeat: the check reads the
  marker first, as numbering, and then hides the rest of the name. A number that another rule
  already drops from the check (a date, a name such as "COVID-19", list numbering, a Czech ordinal)
  gets no line. The response's `checks` carries the three lists as `project_name_numbers`,
  `expert_name_numbers` and `scale_unit_numbers`, empty by default, and `numbers_grounded` stays
  true while only they are filled. A client that does not read them shows no line for such a number,
  so the panel that reads them ships before the server that fills them.

Invisible formatting characters, such as zero-width spaces and text-direction overrides, are
removed from the answer before the checks and before it is shown, and from the passages and the
project data the model reads, so that they cannot hide a number or split one in two. The answer
loses them also when it writes them as HTML character references, such as `&#8203;` or `&#x202E;`,
both in the panel and for a client of the API.

The tags that mark reference text for the model (`<docs>`, `<project_data>`, `<earlier_answer>`)
are removed from the answer as well, wherever the model wrote them, and the text between them
stays.

A failed check does not block the answer and does not regenerate it. The answer arrives with a flag,
and the panel shows an orange warning under it: numbers not confirmed, or a citation that is
invalid. The citation warning quotes the brackets it means ("A citation points to no source:
[1, 9]"); the answer and its markers stay as they are. The numbers from a name or the unit are not a
failed check: they come on their own neutral line and do not raise the warning. With sources hidden,
as on production, only the number warning can appear, and it covers the numbers of a bracket that is
still shown (see
[Sources on production and on the dev environment](#sources-on-production-and-on-the-dev-environment)).
Answering again would cost another model call and could fail the same way, while the warning tells
you what to verify. On the sealed set, 3% of the answers had a number the check could not confirm,
and 1% cited a passage that did not exist. That figure was measured before numbers from names got
their own lines, so later runs are not comparable with it.

The number check has limits. It sees the numbers but not what they belong to, so a real number
attached to the wrong quantity passes. Numbers written as words are not checked, and neither is a
number written inside a bare URL. While the sources are shown, a bracket of whole numbers of up to
three digits is read as a citation, so the numbers of `[6, 8, 11]` are not checked as values and
those of `[1000, 2000]` are. A source named in round brackets, `(Source 3)`, or with a dagger,
`【1†source】`, is no citation for the check.

The panel shows only the text of a link and nothing of an image, and the check reads them the same
way. The brackets and the target of a link are taken out, with a title if it has one, and so is a
whole image: `[see](9999)` reports nothing, `[5](https://a.example)` is the number 5 and `-[5](u)`
is -5. The number of such a link names a source as well, so `[7](https://a.example)` fails the
citation check when the turn has no source 7. A link that takes its target from a definition
(`[5][r]` with a line `[r]: url`) is read the same way, and `[1][2]` stays two citations. A target
that belongs to no link is text for the panel, so its number is checked: `total](7000)`,
`\[see](9999)` and `` `[x](7000)` `` report it. The check finds the paragraphs with markdown-it, and
the panel's parser may find others around a list, a quote, a line that may start HTML, a line that
holds only a no-break space, or one indented by a tab or four spaces. What is a link for one may
then be text for the other, so an answer with both such a line and a link is read a second time with
the targets and the images as text. The two do not agree on every link definition either. An answer
with a line that may be one is read both ways too, and once more as if it had none. A number that
any reading finds unsupported is reported. The cost is a warning about a number that the panel may
hide. The line of a definition itself is always read as text, though the panel hides it. A number
that a link splits is read in pieces, as one split by emphasis is.

A word of letters that starts with a capital, a hyphen and digits is a name (`COVID-19`, `GPT-4`,
`Euro-6`) and is not checked. It is not a name when the word is a listed currency (`EUR-5`), or the
unit of the number before it: one that `_CAPITAL_UNITS` lists, such as MW, GWh or MB (`5 MW-7`), or
a word that follows both numbers (`5 Points-7 Points`). The end of a word that a raised or lowered
character joins is no name either, so `W/m²K-0.30` reports 0.30. Nor is it a name when a space and a
group that starts with 0 follow the digits, as such a group is no number of its own: `Change-5 000`
is read as 5 000.

A space may group thousands: the plain one, a no-break one, or one of a fixed width such as the
thin, the figure or the punctuation space (U+2000 to U+200A and U+205F), also when it is written as
a character reference (`40&thinsp;000`). The panel renders no LaTeX, but the check reads how LaTeX
parts the digits of a number. Before a group of three digits `\,`, `{\,}`, `\:`, `\;` and a
backslash with a space are such a space, so `$40\,000$` is 40 000. `{,}` is a comma, and the number
has the values that a plain one gives it, so `$6{,}45$` is 6.45, and `$40{,}000$` passes when the
data holds 40 000 or, as `40,000` does, 40. A `\,` before other digits is a comma too, as the panel
shows it. The warning names such a number with a plain space or comma.

A number is read every way it can be, and one reading with all its numbers supported is enough.
`14,19` is 14.19 or the list 14 and 19, `1,234` is 1234 or 1 and 234, `1.234` is 1.234 or 1234, and
`100 200 300` is one number or three. `12.345.678` is only 12345678, and `1.422,7` is one number with
a dot for the thousands and a decimal comma, unless another part follows, as in the list
`(1.500,2.500)`. A group of three digits that starts with 0 is a group of thousands and never a
number of a list, so `5 000` is 5000 alone. `5,000` still passes when the data holds 5, because a
comma before three digits may be a decimal comma. A number that fits no reading, such as `1,000,5`
or `0.000.000`, is reported even when the data holds the same text. A percentage is compared as
written, so 0.2 in the data does not support `20 %`.

A mark of size right after a number belongs to it: `k` and `tis.` for thousands, `M`, `mil.`, `mio`,
`mln` and `mn` for millions, `bn`, `mld.` and `mrd` for billions (`_SIZES`). The data supports
`250k` when it holds 250 or a value that rounds to 250 thousand, and a source that writes `250k`
states both. The `x` of a multiple before a word (`7x higher`) is no part of a unit either, so the 7
is checked. The list is closed. `K`, `B` and `m` stay out of it, because `4K` and `9B` are parts of
names and `5m` is a length or a time, and so does a number after a word and a hyphen (`GPT-4k`).

The same abbreviations but `k` and `M`, and the words thousand, million and billion in English and
Czech, also count one space after a number, in any case (`_SIZE_WORDS`). The data supports `75 mil.
Kč` when it holds 75 or 75 000 000, and a source that writes `7.5 billion` states 7.5 and
7 500 000 000. The Czech `bilion` is a million millions. The first number of a range shares the size
of the second, also when that one is glued to it: in `200-250k`, `5 až 60 miliard` and `$5 to $60
million` the data may hold either number as written or multiplied out. Any two numbers with a dash,
"to", "and", "or" or their Czech words between them are read as such a range, so the 2 of `Expert 2 -
5 million` may be 2 million as well. A number with a size or a unit of its own shares none (`5% to 60
million`). A zero takes no size, because every small number rounds to zero million. The warning names
the number without the word.

After a word, a hyphen and digits, two or more groups of thousands may be one number with those
digits or a number of their own, as in `gpt-4 128 000`. Either reading may support it, in the answer
and in a source, and when only 128 000 is supported, the report names the 4 alone. The number is
only read whole with one group (`peak-3 500`), before a group that starts with 0 (`peak-3 000 000`),
after the name of a currency, and after a word that follows a number (`5 mil-7 500 000`).

Any other number next to a letter or an underscore is not checked, so that a unit, a model name or an
identifier is not read as data: `8mm`, `Qwen3`, `a_1`, `x_2027`, `foo_7000_bar`. The digits that a dot
or a comma joins to such a word belong to it (`v1.2.3`, `Qwen3,5`). Those behind a hyphen are checked
(`Qwen3-5` reports 5), and so is the number after such a word and a space (`Q3 250 000`).
The name of a currency is one exception (the ones
`_CURRENCY_NAMES` lists, with k, m or t before them, in any case beside a digit, except `sek` in
small letters, which stands for seconds): an amount glued to it is checked, so `CZK5 000` is 5 000 and `5000CZK` is 5000, while `CZK5a`, `XCZK5` and `úsek3` stay unread. One kind
of underscore is the other exception, a run outside a word that could open or close emphasis by
CommonMark's rules, with a digit right after a run that can open (or a minus sign and then a digit)
or right before a run that can close. The panel shows `__7000__` as bold 7000 and `_7000_` as italic
7000, so the check takes the whole run out before it reads the numbers, and the number is checked,
with its sign: `_-5_` reports -5. It does not pair runs or parse the text for this, and it takes out
a run the panel prints as a literal underscore as well (`_7000`, `7000_`, `` `_7000_` ``,
`x\_7000\_`, `see _1.txt`). The reading never leaves a number glued to an underscore that the panel
hides, and taking a run out never joins text or makes a sign: a filler stands where the run stood
(and a break in front of a minus that the run separates from its digit, so `[4,-_5]` reads 4 and -5
and no citation forms), so `1._7x`, `[4, 12_ 48]`, `5 _000` and `_20_-40` read as they did with the
run in, or with more numbers, and a URL that holds a run stays whole and unread. A number the panel
shows across a mark is read in pieces: `x 3._93_` shows 3.93 and reads 3 and 93. A run inside a word
(`a_1`, `foo_7000_bar`, the closing run of `__7000__CZK`) can do neither and stays. A closing run
after a dot stays as well, so `__7.__ listopadu` reports 7: taking the run out would also turn
`3._ kroku`, with a literal underscore, into an ordinal and hide the 3. A closing run after a word
is no mark either, so `_5. listopadu_` reports 5, as `_Ve 2. kroku_` reports 2. The deleted marks of
`[_7_]` no longer leave a citation, so that 7 is reported. A repeated name (see "Numbers from a name
or the unit" above) keeps the minus sign it ends in, a hyphen, the minus sign U+2212 or a dash that
looks like one (see below), so with a name `Alpha −` the answer `Alpha −_5_` reports −5, as it does
when no name is repeated. The texts the answer is checked against (the passages, the project's
values and the user's own messages) are read the same way, except that their URLs, link targets and
images are read too, so a passage that writes `_7000_` states 7000 and a run before a minus inside a
URL keeps its sign.

A superscript or subscript digit, a fraction, a digit in a circle and a raised or lowered letter
are no letters for this rule, on either side of a number: `100²` is 100, `7000¹ CZK` is 7000 and
`10⁻⁵` reads 10, while `m²`, `H₂O` and `CO₂` hold no number. A raised ordinal ending is part of the
word, so `5ᵗʰ` is not checked, as `5th` is not, and a name or a date stays one beside these marks
(`COVID-19²`, `¹2027-05-17`, a repeated name with `¹` after it). A fraction right after a whole
number belongs to it: `5½` is 5.5 and `1 000½` is 1000.5, and a third, a sixth, a seventh or a
ninth is read with two decimals. A fraction that stands alone is no number, because in the text of
some PDF files the quarter sign is a damaged equals sign: `x ¼ 0.26` reads 0.26, and `5 ½` reads 5.

A minus is a hyphen, the minus sign U+2212 or one of the dashes and hyphens that a reader takes for
it: U+2010 to U+2015 (the en and em dash among them), U+02D7, U+207B, U+2796, U+FE58, U+FE63 and
U+FF0D. One currency may stand between it and the number: a sign (an escaped `\$` included), a
listed name, or a dollar with its letters (`US$`, and the same with CA, AU, NZ, HK, A, C, R and S).
Blanks may follow it, a line break within one paragraph or HTML block among them, so `-$5`, `-€ 5`,
`-Kč 5`, `-US$5` and `**-$5**` report -5. A blank right after the minus makes it punctuation, so
`x – 5` and `x - $5` hold no sign.

The name of a currency is read as a currency sign is: `Kč-5`, `EUR-5`, `[1] EUR-5` and `US$-5` are
-5; `5 Kč-7 Kč`, `5 Kč–7`, `3 Kč-Kč 5` and `US$3-US$5` are ranges; `5 Kč-7` reads -7, as `5 €-7`
does. Two names with a hyphen or a dash between them are a pair and hold no sign (`EUR-CZK 25.3`).

Whether a minus before a number is its sign is decided once, on the text as shown. It is a sign at
the start of the text and after whitespace, an opening bracket, a separator or an operator (`x -5`,
`a=-5`, `<-5`, `10^-5`). It is not one after a letter, a digit or a closing bracket, after the end
of a sentence or an ordinal, after a unit such as `%` or `°`, or after a hyphen, a plus or a minus
sign (`+-5`, `+/-5`, `-–5`). The same character twice is a dash (`5--7`, `––5`), while an en dash
before a hyphen leaves the hyphen a sign (`–-5`). Quotes, pipes, tildes, backticks, backslashes,
currencies and pictures decide nothing by themselves, so what stands before them does: `"-5"` is
signed and `"3"-5` is a range. Two amounts that each end in the same currency sign are a range
(`5 €-7 €`, `5 mil. €-7 mil. €`, `3 €-€5`), while `[1] €-5` is signed. The second amount is
read without its markup, so `3 €-**5** **€**` is a range. An en or em dash, a figure
dash or a horizontal bar after any number with a currency sign makes a range without a second one
(`5 €–7 per month`), except after a citation. The dash of a whole price signs nothing: `5,-€ 7` is 5
and 7, while `(3,-$5)` holds -5. For the sign alone, the check also pairs runs of stars and of
underscores by CommonMark's rules inside each paragraph and heading, passing over code spans, tags
and link targets. A run right before the minus makes it a sign when it opens or could open emphasis
(`**-5**`) and when it is a star the panel shows, as in a product or a power (`2*-5`, `2**-5`). A
run that closes emphasis is looked through, so `**3**-5` is a range and `**Change:**-5` is -5, and
so is an underscore that can open nothing (`x_-5`). Runs and backticks between a sign and its digit
are removed, so `-**5**`, `-$**5**` and `` -`5` `` are -5 and `[4,-_5]` reads 4 and -5 with no
citation formed. A run that pairs with nothing there, as in `-*5`, is removed too, so the number is
checked with a sign, as a number beside a literal underscore is checked.

A character reference is read as the panel shows it, so `&#55;000` is 7000 and `&minus;5` is a minus
and a 5, in numbers, signs, names and dates. It stays as written in code, in an HTML block, inside a
tag or an autolink and after a backslash. A decoded character is text for the check, never markup:
`&#42;` is no emphasis mark, `&#49;.` opens no list, and the 42 of `&#91;42&#93;` is a number to
check, not a citation, so the panel draws no marker for it. An answer that shows a reference as
written is also read with every reference decoded, and a number that either reading finds
unsupported is reported. markdown-it and the panel read a few odd shapes differently, and this way a
reference that only the panel decodes is still checked. After an HTML block that has no end of its
own and may go on further for the panel (`<!--` in a list item or in a quote inside a quote), the
references are read as written too. The same holds for a CDATA section closed after an odd number of
brackets (`]]]>`), which the panel reads as still open, for a tag or a declaration in nested
quotes and lists that the two parsers may end in different places, and from a quote mark four
columns in on the line after a quoted one, which the panel may read as code. The cost is a warning
about a number that is shown as a reference, in code for example. A reference to a character that
changes the direction of text is read both ways too, because the browser may draw the digits around
it as one number or in another order. A few made-up shapes are left where the panel shows a
reference as written and the check reads it decoded alone, such as a tag alone on a line inside a
list item.

The check reads the structure of the answer with markdown-it, and the panel reads it with micromark.
Both follow CommonMark, but a few odd shapes read differently. Where only micromark opens a list or
starts a title, or where one of the reader's guards falls back to text on a shape the panel shows as
a list, the number is checked and the panel may show it as numbering. The cost is a warning the
reader cannot explain. The other way round is a number the check skips that the panel shows as text.
The check is built so that this can hide very little: an item after the first is skipped only when
its number is 1, its place in the list or a repeat of the item before it, and a first item only when
its number is 1 or goes on from the last list at the same place. So the only numbers that can be
skipped wrongly are 1, a number that continues a chain, a repeat, and a number equal to its place
counted from the first number of its list. That first number is checked unless it is 1 or continues
a chain, so where the parsers differ a checked 2024 lets the 2025 and 2026 after it be skipped. A
list goes on from an earlier one only when no line in that list or after it is in doubt, because the
two parsers may end the earlier list in different places around such a line. In doubt are a line of
a link definition that may go on over the next lines and what follows it up to a blank line. An
answer the parser cannot read at all (a lone surrogate) has every number at the start of a line
checked, and the check logs `assistant_list_numbering_unread` once for that text while its reading
stays in the small cache of recent texts.

The check reads the blocks of a text only while its quotes stay under a limit (`_QUOTE_LINES_LIMIT`
in `list_numbering.py`), far above what an answer holds. In an answer over it every number is
reported, a date, a citation and one that the data holds among them, and the same event is logged.
The numbers are read from the text as it stands and once more with dates, names and ordinals taken
out, so a number that runs into one of them is reported on its own as well. As grounding, such a
text supports no number, and the event says that it is a source.

The shapes that read as text are these. An item that cannot interrupt a paragraph (a number other
than 1, or nothing after the marker) does so when it is nested in the first item of its line, comes
after indented code, or follows a link reference definition. So does such an item at the start of
the next list, when the refused item's list holds a line four columns in, or when the text just
before it ends in one, because the panel may read that line as code. The lines under such an item
read as text up to the next blank line. So does a quote marker after four columns of indentation or
a tab, indentation that mixes tabs and spaces, and a tab after a marker that is not the first on its
line. A link reference definition may run over several lines, and an item that cannot interrupt a
paragraph cannot interrupt it after the last of them either. A title whose emphasis the parsers
split differently (`**1. a* x**t`) is text. The last rules are the widest. From the first line that
may start an HTML block (`<` and a letter, `/`, `!` or `?`, after any quote and list marks), or that
holds only a space that is neither a blank nor a tab (a no-break space), to the end of the answer,
nothing counts as numbering, because the two parsers disagree on where such a block ends and what it
swallows under a list item, and one counts that line as blank and the other as text. Lists nested
deeper than 20 levels (an item and its list count one each) are text to markdown-it, so their
numbers are checked while the panel shows list numbers.

## How the answer streams

The panel receives the answer as server-sent events. A `token` event carries the next piece of
text, and the stream ends with one `done` event that carries the whole answer, its sources and the
check results, or with an `error` event. The search and the project data are fetched before the
stream opens, so a refused request is an ordinary HTTP error and never a broken stream. Only
`workflow` streams text. In the other modes the whole answer arrives in the `done` event.

The site sits behind Cloudflare, which closes a connection that stays silent for 100 seconds. The
server therefore sends a keep-alive comment every 15 seconds. The work before the stream opens,
the search and the project data, must finish within 90 seconds, and the whole answer within 180.

## Sources on production and on the dev environment

On the development environment, the answer shows its sources. With sources on, each `[n]`
becomes a link to a list under the answer, where every source shows its document title and section
and opens a short excerpt. A source from the local layer is marked as a local copy. No source links
to its original document yet. When the answer has sources, a `[n]` that points at none of them is
shown struck through; an answer without sources shows every `[n]` as plain text. A marker is one to
three digits, the first of them not a zero, between brackets as the answer writes them, so `[2027]`
and `[1\]` stay plain text. A bracket that the citation check reads and the panel draws no marker
for, such as `[1, 9]`, is named by the warning under the answer when one of its numbers is no
source.

Production does not show sources for now. The setting `ASSISTANT_SHOW_SOURCES` is off there, and it
works on the server, not only in the panel. The server removes the `[n]` markers that name a source
of the turn from the answer, also while it streams, and sends an empty list of sources, so no title
or excerpt reaches the browser at all. Three kinds of bracket stay as written, and the panel shows
them as plain text:

- a bracket with a number that is no source of the turn, such as `[25 000]`, `[500]` or `[0, 1]`;
- several numbers that are a value: right after a word or a sign that a value follows, from a fixed
  list in English and Czech (`The scale is [1-5]`, `hodnoty [1, 2, 3]`, `x = [1, 2]`), or with a
  number written twice (`[1, 1, 2]`);
- a bracket in code, in a span between backticks or in a block fenced with them.

The numbers of a bracket that stays are checked like any other number, because the reader sees a
number there and no citation. That holds for a citation of a source that does not exist too, so
`[4]` in a turn with three sources is reported when nothing in the data says 4. One limit is left: a
bracket with a single number that is also a source, such as `The value is [3]` in a turn with three
sources, reads as a citation and is taken out, and so are several such numbers after any other word.

The search, the instructions and the citation check stay the same. The citation flag is always
reported as valid there, and `unknown_citations` is empty, because a warning about a link you cannot
see would only confuse. The server log still records which sources each answer used.

## How the panel displays an answer

The panel renders a small part of markdown: paragraphs, bold and italic text, lists, inline code
and line breaks. Headings, tables, images and links are reduced to their plain text, and raw HTML
is shown as text, never run. An answer therefore cannot place a link or a script in the page. The
only links in an answer are its own `[n]` markers, when sources are on. Your own messages are shown
as plain text.

The panel marks the text of each answer for software that reads the page: schema.org microdata
says that its digital source is trained algorithmic media, which means that a generative model
wrote it. The API says the same in every answer, from its first piece, as `digital_source_type`, so
an answer that breaks off has the mark too. The mark is not part of the text, so text you copy out
of the panel does not carry it. When you pass such text on, say yourself that an AI wrote it. No tool
checks whether a text came from the assistant.

## Limits on use

Any signed-in user can use the assistant. These limits keep one user, or a burst of users, from
exhausting the service:

| Limit | Value |
|---|---|
| Messages per user | 60 an hour |
| Requests per address | 20 a minute |
| Messages per address | 240 an hour, shared by everyone using the assistant from one network address, such as an office or university network |
| Messages across all users | 600 an hour |
| Answers at the same time | 8 per server process, 2 per user |
| Length of one message | 4,000 characters |
| Tool calls per answer (`agent` and `hybrid` only) | 4 |
| Search and project data, before the stream opens | 90 seconds |
| Whole answer | 180 seconds |

The two time limits are ceilings, not typical times. Most answers arrive within a minute.

A refused message gets a plain explanation in the panel, and a limit refusal says how long to wait.
The server never shows the text of an internal error.

## The model provider

All three model roles, the answer, the query translation and the embeddings, run at
[OVHcloud AI Endpoints](https://www.ovhcloud.com/en/public-cloud/ai-endpoints/). The service hosts
open-weight models behind the common chat completions API that most model hosts share, the same
request format that local model servers accept. The answer and the translation
use `Qwen3.5-9B`, and the embeddings use `bge-m3`.

OVHcloud was chosen because user data must stay in the EU. It was the only provider found that
serves these exact models from the EU, with terms that keep no questions or answers and do not use
them for training. Routers that pass requests on to compute mostly outside the EU were ruled out.
A first question without a project sends about 1,300 tokens to the model, a first question about a
project with thirteen opinions about 2,200, and the answer comes on top. A later question also sends
the earlier messages.

The server talks to the provider through LangChain's client for that API, on the
`/v1/chat/completions` and `/v1/embeddings` endpoints. Each role is configured separately, so each
one can point at the hosted API or at a model server on a developer's machine:

| Role | Provider setting | Model setting | Address setting |
|---|---|---|---|
| Answer | `ASSISTANT_ANSWER_PROVIDER` | `ASSISTANT_ANSWER_LLM_MODEL` | `ASSISTANT_ANSWER_LLM_BASE_URL` |
| Query translation | `ASSISTANT_LLM_PROVIDER` | `ASSISTANT_LLM_MODEL` | `ASSISTANT_LLM_BASE_URL` |
| Embeddings | `ASSISTANT_EMBEDDING_PROVIDER` | `ASSISTANT_EMBEDDING_MODEL` | `ASSISTANT_EMBEDDING_BASE_URL` |

On the deployed services every role is set to `api`, and all three addresses are
`https://oai.endpoints.kepler.ai.cloud.ovh.net/v1`. One key, `ASSISTANT_API_KEY_OVH`, serves all
three. It is sent only to a role set to `api`. When the assistant is switched on, the server refuses
to start a deployed service whose roles are not all hosted. Two details of the hosted API shape the
code:

- `Qwen3.5-9B` reasons by default, and on this API it spends every token on reasoning. Each
  request therefore sends `reasoning_effort: "none"` (setting `ASSISTANT_API_REASONING_EFFORT`).
- The embeddings endpoint refuses more than 25 texts in one request, so the corpus is embedded in
  batches of 16.

On a developer's machine the same roles run on local llama.cpp servers. The hosted `bge-m3` gives
the same vectors as the local one, with a cosine similarity of at least 0.9997, so a corpus indexed
on either works with both. The hosted answer model delivered as many facts as the local one in
testing, but it made more claims that the passages do not support. It also varies between runs at
temperature 0: repeated, 18 of 32 answers came back word for word the same. Where the data goes
and who processes it is in [What the assistant sends](user/security.md#what-the-assistant-sends).
Every service that handles data, with the region it runs in, is listed in
[Where the data is processed](data-location.md).

## How the decisions were measured

The numbers on this page come from evaluations run before each decision, with the rule for
accepting a change written down before the run.

- **Search** was tuned on 15 development questions and confirmed on 37 held-out questions, 17 in
  English and 20 in Czech, written without seeing any search results. A setup chosen as the best of
  hundreds on 15 questions can be among the worst on new ones, and one was. Defaults are therefore
  never picked on the development set alone. The golden set has since grown to 35 questions. One
  went with the page it asked about, and of the 34 left 14 are also in the held-out set. In the last
  change, the number of candidates and the word weight were taken from the middle of a range that
  gives nearly the same result. The held-out questions helped to choose that change, so its figures
  are no longer an independent check. 16 more questions, in other words than the documents, were
  written to see that the meaning search still counts.
- **Answers** were confirmed once on a sealed set of 80 questions, 42 in English and 38 in Czech,
  60 about the documents and 20 about a project. The set stayed locked until the rule was written,
  and nothing was tuned on it afterwards.
- **Judging** was done by language models that did not know which setup wrote which answer. They
  scored the share of expected facts delivered and the claims not supported by the sources. A
  second judge rescored a quarter of the answers to measure agreement.
- **Comparisons** use a paired bootstrap over the questions, so a difference counts only when its
  interval excludes zero.

The limits of this evidence matter as much as the numbers. It covers one corpus and one prompt
family, and the questions were written and judged by models. It shows which choice was better here.
It does not show how good the answers are in general.
