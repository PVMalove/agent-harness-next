# Reference

The reference lists CLI commands, project subagents, process labels and terms. Look here for an exact name or
meaning; step-by-step scenarios live in the [guides](../guides/index.md).

<div class="ah-cards ah-cards--four">
  <a class="ah-card" href="cli/">
    <span class="i">⌘</span>
    <b>CLI</b>
    <span>Install, update and diagnostic commands, their flags and exit codes.</span>
  </a>
  <a class="ah-card" href="../agents/">
    <span class="i">◆</span>
    <b>Agents</b>
    <span>Project subagents and the instructions for Git, the tracker, labels and artifacts.</span>
  </a>
  <a class="ah-card" href="labels/">
    <span class="i">◇</span>
    <b>Labels</b>
    <span>Label axes, the single-state-label rule and pipeline transitions.</span>
  </a>
  <a class="ah-card" href="glossary/">
    <span class="i">≡</span>
    <b>Glossary</b>
    <span>Term definitions and the words that should not replace them.</span>
  </a>
  <a class="ah-card" href="translations/">
    <span class="i">⇄</span>
    <b>Translations</b>
    <span>An index of the localized skill, hook and agent texts.</span>
  </a>
</div>

Skills and hooks have their own tabs: the [skill catalog](../skills/index.md) with the
[quick index](skills.md), and the [hook catalog](../hooks/index.md) with the
[policy and profiles](hooks.md).

## Glossary

<div class="ah-ref-glossary" id="ah-ref-glossary">
  <div class="ah-ref-glossary-head">
    <div>
      <b>All project terms</b>
      <span>Definitions, English equivalents, and notes on how these concepts should not be named. A dictionary for documentation, the CLI, and configuration.</span>
    </div>
    <a class="md-button md-button--primary" href="glossary/">Open the glossary</a>
  </div>
  <form class="ah-ref-glossary-search" action="glossary/" method="get" role="search">
    <input type="search" name="term" placeholder="Find a term: capability, lease, supervisor…" aria-label="Search the glossary" autocomplete="off" spellcheck="false">
    <button type="submit">Search</button>
  </form>
  <div class="ah-ref-glossary-links" role="group" aria-label="Term categories">
    <a href="glossary/?category=architecture">Architecture and code <span>46</span></a>
    <a href="glossary/?category=files">File system and runtime <span>23</span></a>
    <a href="glossary/?category=tasks">Tasks and artifacts <span>46</span></a>
    <a href="glossary/?sort=az">Alphabetical A–Z</a>
  </div>
</div>

## How it works

The [CLI](cli.md) commands that read or change a project take the path to it and do not depend on the current directory. The project
configuration is a strict contract: an unknown field is an error and is not skipped silently. The fields are
described in the [settings](../getting-started/settings/index.md).
