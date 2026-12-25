import {create} from "zustand";

type HubFocus = {
  /** A page the person was sent to from somewhere else, such as the report a scheduled research left. */
  researchId: number | null;
  /** What was already typed on the start screen, carried to the research or compare page. */
  question: string;
  /** Goes up when an account is added, changed or removed, so an open page asks again. */
  accountsVersion: number;
};

export const useHubFocus = create<HubFocus>(() => ({researchId: null, question: "", accountsVersion: 0}));

export const accountsChanged = () => useHubFocus.setState((state) => ({accountsVersion: state.accountsVersion + 1}));

/** What the person already typed on the start screen. The page that takes it calls `clearQuestion` once it is open. */
export const carriedQuestion = () => useHubFocus.getState().question;
export const clearQuestion = () => useHubFocus.setState({question: ""});
