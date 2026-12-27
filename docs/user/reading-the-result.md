# Reading the result

You get four numbers and a chart. Three of the numbers are candidate answers, and the fourth is
half the distance between the mean and the median.

## Contents

- [The four figures](#the-four-figures)
- [What the chart shows](#what-the-chart-shows)
- [Reading an agreement result](#reading-an-agreement-result)
- [Words used on this page](#words-used-on-this-page)

## The four figures

**Best compromise (ΓΩMean)** is the answer. It is calculated as the midpoint of the other two:
each of its three components is the average of the mean's and the median's. It refuses to choose
between them. This is the figure to quote.

**Arithmetic mean (Γ)** averages the opinions component by component: all the lower bounds
together, all the peaks together, all the upper bounds together. It uses every opinion, which is
its virtue and its flaw. One expert at an extreme drags it.

**Median (Ω)** sorts the opinions by centroid and takes the middle one. It ignores how far out the
extremes are, so an outlier cannot drag it. That is its virtue, and its flaw is the same: it also
ignores a genuine minority.

**Maximum error (Δmax)** is not an error in your data. It is half the distance between the centers of
the mean and the median, which is also exactly how far the compromise had to travel from each of
them. When the panel agrees, both land in the same place and Δmax is near zero. When the two land
apart, Δmax is the price of reconciling them.

Δmax is read against your scale, never on its own, and the app does that for you. It divides Δmax
by the width of the scale and labels the result: up to 5 percent is High Confidence, up to 10 is
Moderate, beyond that is Low. The label says how close the mean and the median are, not whether
the experts agree. A Δmax of 6 is 6 percent of a 0 to 100 scale and 0.06 percent of a 0
to 10000 one, and those are not the same finding.

Now the part that catches people, including me. **A small Δmax does not mean the panel agreed.**
Δmax is half the distance between the mean and the median, not the distance between the experts. The
clearest case is two equal camps that mirror each other. The mean and the median both land halfway
between them, Δmax is zero, and the badge reads High Confidence on a panel that is split down the
middle. The [worked example](worked-example.md) is an uneven split, eight experts against five,
forty points apart. The app reports Moderate Confidence, and that label does not say there are two
camps either.

Which is why the chart is not decoration.

![The result card: the compromise, its spread, the confidence badge, and the three components](img/project-results.png)

## What the chart shows

The horizontal axis is your scale. The vertical axis is membership, running from 0 to 1: how
strongly a value belongs to an opinion. A triangle peaks at 1 at the expert's best guess and
falls to 0 at the bounds.

Thin grey triangles are individual opinions. The three lines of the result carry their names and
centroids: the arithmetic mean is dashed, the median dotted, and the best compromise is the thick
solid line. The other two views and the exported report draw them the same way. Turning on **Show
individual opinions** puts the grey triangles behind the result, and that view answers the question
the numbers cannot: whether your panel is one group with some spread, or two groups with a gap between
them.

Those two situations can produce the same compromise. They do not mean the same thing.

![The triangle chart with the three aggregate curves](img/project-triangle.png)

The same result in the other two views. Landscape is what opens by default, and Centroid
collapses each opinion to a single point, which turns a crowd of overlapping triangles into
something you can count.

![The landscape view of the same result](img/project-landscape.png)

![The centroid view: one dot per opinion, eight in the left cluster and five in the right, with the median line among the left dots, the compromise line at the last of them and the mean line in the gap](img/project-centroid.png)

On this panel the centroid view is the one that settles the argument. Thirteen dots, two clusters, nothing in between, and the mean sitting out in the empty middle where no expert put anything.

## Reading an agreement result

The method has a second mode for "should we" questions rather than "how much" ones. A project whose
scale runs 0 to 100 with no unit is read as an agreement scale. Experts enter triangles on that
scale as usual: 0 is strongly disagree, 25 rather disagree, 50 neutral, 75 rather agree and 100
strongly agree.

Under the best compromise, the result screen names the closest of the five steps, for example: On
the agreement scale the result is closest to "Rather disagree" (25). When the result lies exactly
between two steps, the sentence names both. The exported PDF says the same. The sentence draws no
conclusion. What follows from the result is for you to decide. It also does not say whether the
experts agree with each other: a group in which half answer 0 and half 100 gets "Neutral" (50). The
four figures and the chart are the same as in any other project.

![The result card of an agreement project: a best compromise of 75.00 and, under it, the sentence that names the closest step, "Rather agree" (75)](img/project-likert-verdict.png)

A blank unit on a 0 to 100 scale is what switches this on. If the quantity you ask about is
measured from 0 to 100, give it a unit such as `%`, and the sentence does not appear.

## Words used on this page

**Fuzzy triangular number.** Three values, lower and peak and upper, forming a triangle. In an
opinion they are the lowest value, the best guess and the highest value, and they say both what you
think and how sure you are.

**Centroid.** The center of gravity of a triangle, `(lower + peak + upper) / 3`. It collapses a
fuzzy number back to one figure when you need to sort or compare.

**Membership function.** What the vertical axis measures. Membership is 1 at the peak and falls
linearly to 0 at each bound.

Next: [the assistant](assistant.md), which can explain a result in plain words.
