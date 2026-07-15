import { create } from "zustand";

type StudioState = {
  selectedBookId: string | null;
  selectedChapterId: string | null;
  selectedVoiceId: string | null;
  activeJobId: string | null;
  setBook: (id: string | null) => void;
  setChapter: (id: string | null) => void;
  setVoice: (id: string | null) => void;
  setJob: (id: string | null) => void;
};

export const useStudio = create<StudioState>((set) => ({
  selectedBookId: null,
  selectedChapterId: null,
  selectedVoiceId: null,
  activeJobId: null,
  setBook: (selectedBookId) => set({ selectedBookId, selectedChapterId: null }),
  setChapter: (selectedChapterId) => set({ selectedChapterId }),
  setVoice: (selectedVoiceId) => set({ selectedVoiceId }),
  setJob: (activeJobId) => set({ activeJobId }),
}));

