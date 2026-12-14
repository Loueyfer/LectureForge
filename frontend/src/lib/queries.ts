"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./api";
import type {
  BankQuestion,
  Course,
  Coverage,
  Generation,
  GenerationDetail,
  Item,
  Job,
  Lecture,
  Stats,
  Topic,
  User,
} from "./types";

export const qk = {
  me: ["me"] as const,
  courses: ["courses"] as const,
  course: (id: string) => ["course", id] as const,
  lectures: (courseId: string) => ["lectures", courseId] as const,
  topics: (lectureId: string) => ["topics", lectureId] as const,
  generations: (courseId?: string) => ["generations", courseId ?? "all"] as const,
  generation: (id: string) => ["generation", id] as const,
  coverage: (id: string) => ["coverage", id] as const,
  courseCoverage: (id: string) => ["course-coverage", id] as const,
  job: (id: string) => ["job", id] as const,
  bank: (params: string) => ["bank", params] as const,
  bankTags: ["bank-tags"] as const,
  stats: ["stats"] as const,
  models: ["models"] as const,
};

export const useMe = () =>
  useQuery({ queryKey: qk.me, queryFn: () => api<User>("/auth/me"), retry: false, staleTime: 60_000 });

export const useStats = () => useQuery({ queryKey: qk.stats, queryFn: () => api<Stats>("/stats") });

export const useCourses = () => useQuery({ queryKey: qk.courses, queryFn: () => api<Course[]>("/courses") });

export const useCourse = (id: string) =>
  useQuery({ queryKey: qk.course(id), queryFn: () => api<Course>(`/courses/${id}`), enabled: !!id });

export function useLectures(courseId: string) {
  return useQuery({
    queryKey: qk.lectures(courseId),
    queryFn: () => api<Lecture[]>(`/courses/${courseId}/lectures`),
    enabled: !!courseId,
    // poll while something is being processed
    refetchInterval: (q) =>
      q.state.data?.some((l) => l.status === "pending" || l.status === "processing") ? 1500 : false,
  });
}

export const useTopics = (lectureId: string, enabled = true) =>
  useQuery({
    queryKey: qk.topics(lectureId),
    queryFn: () => api<Topic[]>(`/lectures/${lectureId}/topics`),
    enabled: enabled && !!lectureId,
  });

export const useGenerations = (courseId?: string) =>
  useQuery({
    queryKey: qk.generations(courseId),
    queryFn: () => api<Generation[]>(`/generations${courseId ? `?course_id=${courseId}` : ""}`),
    refetchInterval: (q) =>
      q.state.data?.some((g) => g.status === "queued" || g.status === "running") ? 3000 : false,
  });

export function useGeneration(id: string) {
  return useQuery({
    queryKey: qk.generation(id),
    queryFn: () => api<GenerationDetail>(`/generations/${id}`),
    enabled: !!id,
    refetchInterval: (q) => {
      const s = q.state.data?.status;
      return s === "queued" || s === "running" ? 1200 : false;
    },
  });
}

export function useJob(id: string | null | undefined) {
  return useQuery({
    queryKey: qk.job(id ?? ""),
    queryFn: () => api<Job>(`/jobs/${id}`),
    enabled: !!id,
    refetchInterval: (q) => {
      const s = q.state.data?.status;
      return !s || s === "queued" || s === "running" ? 1000 : false;
    },
  });
}

export const useCoverage = (generationId: string, enabled = true) =>
  useQuery({
    queryKey: qk.coverage(generationId),
    queryFn: () => api<Coverage>(`/generations/${generationId}/coverage`),
    enabled: enabled && !!generationId,
  });

export const useCourseCoverage = (courseId: string, enabled = true) =>
  useQuery({
    queryKey: qk.courseCoverage(courseId),
    queryFn: () => api<Coverage>(`/courses/${courseId}/coverage`),
    enabled: enabled && !!courseId,
  });

export const useBank = (params: URLSearchParams) =>
  useQuery({
    queryKey: qk.bank(params.toString()),
    queryFn: () => api<BankQuestion[]>(`/bank?${params.toString()}`),
  });

export const useBankTags = () => useQuery({ queryKey: qk.bankTags, queryFn: () => api<string[]>("/bank/tags") });

export function useUpdateItem(generationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: Partial<Item> }) =>
      api<Item>(`/items/${id}`, { method: "PATCH", json: patch as Record<string, unknown> }),
    onSuccess: (item) => {
      qc.setQueryData<GenerationDetail>(qk.generation(generationId), (old) =>
        old ? { ...old, items: old.items.map((i) => (i.id === item.id ? item : i)) } : old,
      );
    },
  });
}
