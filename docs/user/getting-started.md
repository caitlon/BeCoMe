# Getting started

You need an account, a question, a scale, and some experts. This page covers all four. It takes
about ten minutes, and the first five of those are already done for you.

## Your account comes with a worked example

Register at [becomify.app](https://www.becomify.app), confirm the link that arrives by email, and
sign in. Your projects list will not be empty: every new account receives an example project with
thirteen real expert opinions already in it, drawn from a Czech flood prevention panel.

Open it before you create anything of your own. It is finished work, so you can see what the result
looks like and what the chart is telling you without first having to produce a panel. The
[worked example](worked-example.md) walks through the same numbers in detail.

You can add your own opinion to the example project to see how the compromise moves, and delete the
project when you no longer need it. You cannot invite experts into it, and that is deliberate:
everyone's copy starts from the same thirteen opinions.

![The projects list on a new account, with the example project at the top](img/projects-list.png)

## Create a project

A project is one question put to one panel. Click **New Project** and fill in four things.

Whoever creates a project is its organizer (`admin` in the API). The organizer invites the
experts, and can hand the project over to another member.

The **name** and **description** are for the experts, not for you. They are the whole briefing.
An expert opens the invitation, reads these two fields, and answers. If the description does not
say what is being asked, you will get answers to different questions and no amount of aggregation
will fix that.

The **scale** is the range the answer lives in, and it is the field people get wrong. Set the
minimum, the maximum, and the unit: `0` to `100` with unit `%`, or `0` to `200` with unit
`CZK billions`. The scale is not a guess at the answer. It is the boundary of what an answer could
possibly be, and every opinion has to fit inside it.

![The new project dialog, with the name, description and scale fields, and the hint under the unit](img/new-project.png)

!!! note "Leave the unit blank for an agreement question"

    The method has a second mode for "should we" questions. To use it, set the scale to 0 to 100
    and leave the unit blank. The result then also names the closest step of the agreement scale,
    from strongly disagree to strongly agree. A quantity measured from 0 to 100 must carry its unit,
    such as `%`, or the project is read as an agreement question. [Reading an agreement
    result](reading-the-result.md#reading-an-agreement-result) shows what you get.

## Invite the experts

Open the project and click **Invite Experts**. You invite by email address, and the address has to
belong to someone who already has an account. There is no invitation to a stranger: the person
signs up first, then you invite them.

They will find the invitation in their **Invitations** tab. No email is sent, so tell them to
look there. Until they accept it they are not on the panel and their absence does not hold anything
up.

Once an expert accepts the invitation, they see every opinion already given, with the name of its
author, and the running result, before they enter their own. If you want independent opinions, ask
the experts to settle on their three numbers before they open the project.

## What happens next

Nothing, until the experts answer. The result appears once opinions arrive, and it updates as more
of them do, so an early result is a real result for the experts who have answered so far. Watching
it move as the panel fills in is often more informative than the final number.

Next: [running a decision](running-a-decision.md), which covers the three ways an expert can
express an opinion.
