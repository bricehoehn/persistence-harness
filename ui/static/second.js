// The other half of the Live view of a run with two models: the files of the Live view once more, all in one function,
// so that each half has its own state and its own elements. The PC puts them where the marked line stands (ui/server.py).
// What the page has only once is the first half's.
"use strict";

function secondHalf(Half) {
  const PANELS = {}, Activity = watchActivity();
  const openDrawer = (tab) => Halves.open(tab, Half);
  const detailVisible = (tab) => Halves.shows(tab, Half);
  // (about the page, or the program: said and drawn once)
  const readObservation = () => {}, readApproval = (id) => Half.other.readApproval(id, Half), showOtherMachine = () => {};
  const rememberEdit = (form, type) => Half.other.rememberEdit(form, type === "planned" ? "plannedOther" : type);

  // [[the files of the Live view]]

  Page.run = "";                                          // (this one's name for its run comes with its first answer)
  for (const key of ["starting", "startAsked", "observation", "approval", "tab", "tabAsked", "callOff", "enlargedFrom", "dictation", "markOpen", "drawerFrom"]) {
    Object.defineProperty(S, key, { get: () => Half.other.S[key], set: (value) => { Half.other.S[key] = value; } });
  }
  Object.defineProperty(S, "plannedEditor", { get: () => Half.other.S.plannedOtherEditor });
  return live();
}
