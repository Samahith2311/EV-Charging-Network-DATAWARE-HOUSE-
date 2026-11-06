# 1. Introduction

## 1.1 Background
Electric-vehicle (EV) adoption in India is growing, and charging operators need to know when and where
demand peaks, which stations are under- or over-used, and which chargers fail. These questions are
analytical (aggregations over millions of events), which is the job of a data warehouse rather than an
operational database.

## 1.2 Problem statement
Design and implement a data warehouse for EV charging sessions that supports OLAP, time-series and
spatial analysis, reacts to faults automatically (active database), keeps station history (temporal), and
is tuned with measured query optimisation.

## 1.3 Objectives
1. Model a star/galaxy schema (fact and dimension collections).
2. Support slice, dice, roll-up, drill-down, pivot and cube operations.
3. Detect charger faults automatically (3 failures on a connector in 24 hours) and record status history (SCD2).
4. Answer six business questions (peak load, utilization, revenue per kWh, weekend vs weekday, failure rate,
   month-over-month growth).
5. Improve query performance and prove it with before/after `explain` output.

## 1.4 Scope and data
Real data: BEE India station registry (29,000+ stations), TSSPDCL Hyderabad EV-charging consumption, BESCOM
Bengaluru annual consumption. Synthetic data: 200 stations and 75,000 charging sessions (2022-2024), generated
with documented realism rules (see chapter 5) because public session-level data does not exist.

## 1.5 Report organisation
Chapter 2 surveys related work, chapter 3 gives the architecture, chapter 4 the database design, chapter 5 the
implementation, chapter 6 the results, chapter 7 the conclusion and future scope.
