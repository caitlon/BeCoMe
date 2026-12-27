import "@/i18n/english/projects";
import { useRef, useState } from "react";
import { Link } from "react-router";
import { m as motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Users, Key, MoreHorizontal, Loader2, Mail, Inbox, AlertTriangle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Badge } from "@/components/ui/badge";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useForgetAssistantProject } from "@/components/assistant";
import { EmptyState } from "@/components/EmptyState";
import { PageSpinner } from "@/components/PageSpinner";
import { PageHeader } from "@/components/layout/PageHeader";
import { PageShell } from "@/components/layout/PageShell";
import { CreateProjectModal } from "@/components/modals/CreateProjectModal";
import { InviteExpertModal } from "@/components/modals/InviteExpertModal";
import { DeleteConfirmModal } from "@/components/modals/DeleteConfirmModal";
import { api } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";
import { ProjectWithRole } from "@/types/api";
import { isUnauthorized } from "@/lib/errors";
import { forgetProject } from "@/lib/gone-projects";
import { neighbourControl } from "@/lib/focus";
import { useErrorToast } from "@/hooks/use-error-toast";
import { useToast } from "@/hooks/use-toast";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { formatDate } from "@/lib/formatDate";
import { useFocusAfterAnswer, useFocusAfterLoadMore } from "./projects-focus";

// Multiple of the 1/2/3-column grid so every full page fills whole rows.
const PAGE_SIZE = 24;

// Every card at once: cards that take turns keep the last one of a full page hidden for about two
// seconds, and a list that fades adds its own fade on top.
const cardFade = {
  initial: { opacity: 0, y: 20 },
  animate: {
    opacity: 1,
    y: 0,
    transition: { duration: 0.2, ease: [0.25, 0.46, 0.45, 0.94] },
  },
} as const;

const Projects = () => {
  const { t, i18n } = useTranslation("projects");
  const { t: tCommon } = useTranslation();
  const { toast } = useToast();
  const showError = useErrorToast();
  useDocumentTitle(tCommon("pageTitle.projects"));
  const queryClient = useQueryClient();
  const forgetAssistantProject = useForgetAssistantProject();
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [inviteModalOpen, setInviteModalOpen] = useState(false);
  const [deleteModalOpen, setDeleteModalOpen] = useState(false);
  const [selectedProject, setSelectedProject] = useState<ProjectWithRole | null>(null);
  const newProjectButton = useRef<HTMLButtonElement>(null);
  const projectsPanel = useRef<HTMLDivElement>(null);
  const invitationsPanel = useRef<HTMLDivElement>(null);

  const projectsQuery = useInfiniteQuery({
    queryKey: queryKeys.projects,
    queryFn: ({ pageParam }) => api.getProjects({ limit: PAGE_SIZE, cursor: pageParam }),
    initialPageParam: undefined as string | undefined,
    // The list endpoint returns no total count: a full page means there may
    // be more, a short page means the end was reached.
    getNextPageParam: (lastPage) =>
      lastPage.length === PAGE_SIZE ? lastPage[lastPage.length - 1].cursor : undefined,
  });
  const invitationsQuery = useQuery({
    queryKey: queryKeys.invitations,
    queryFn: () => api.getInvitations(),
  });

  const projects = projectsQuery.data?.pages.flat() ?? [];
  const invitations = invitationsQuery.data ?? [];
  const isLoading = projectsQuery.isPending || invitationsQuery.isPending;
  // isLoadingError only: a failed background refetch keeps cached data on
  // screen and should not replace it with the inline error state.
  const hasLoadError = projectsQuery.isLoadingError || invitationsQuery.isLoadingError;

  const noteAnswer = useFocusAfterAnswer(invitationsQuery.data, invitationsPanel);
  const noteLoadMore = useFocusAfterLoadMore(
    {
      ids: projects.map(({ id }) => id),
      hasNextPage: projectsQuery.hasNextPage,
      isFetchingNextPage: projectsQuery.isFetchingNextPage,
    },
    projectsPanel,
  );

  const invalidateLists = () => {
    queryClient.invalidateQueries({ queryKey: queryKeys.projects });
    queryClient.invalidateQueries({ queryKey: queryKeys.invitations });
  };

  // The pressed button stays until the list is read again, so a second press can still come.
  const sentAnswers = useRef(new Set<string>());

  const acceptInvitation = useMutation({
    mutationFn: (invitationId: string) => api.acceptInvitation(invitationId),
    onSuccess: () => {
      toast({ title: t("toast.invitationAccepted") });
      invalidateLists();
    },
    onError: (error, invitationId) => {
      sentAnswers.current.delete(invitationId);
      // A 401 here already triggered the silent-refresh/session-expired flow in
      // the ApiClient; that toast is the single source of truth, so skip this one.
      if (isUnauthorized(error)) return;
      showError(error, t("toast.error"), t("toast.acceptFailed"));
      invalidateLists();
    },
  });

  const declineInvitation = useMutation({
    mutationFn: (invitationId: string) => api.declineInvitation(invitationId),
    onSuccess: () => {
      toast({ title: t("toast.invitationDeclined") });
      invalidateLists();
    },
    onError: (error, invitationId) => {
      sentAnswers.current.delete(invitationId);
      if (isUnauthorized(error)) return;
      showError(error, t("toast.error"), t("toast.declineFailed"));
      invalidateLists();
    },
  });

  const answerInvitation = (send: (id: string) => void, invitationId: string) => {
    if (sentAnswers.current.has(invitationId)) return;
    sentAnswers.current.add(invitationId);
    noteAnswer(invitationId);
    send(invitationId);
  };

  const deleteProject = useMutation({
    mutationFn: (projectId: string) => api.deleteProject(projectId),
    onSuccess: (_data, projectId) => {
      toast({ title: t("toast.projectDeleted") });
      setDeleteModalOpen(false);
      setSelectedProject(null);
      forgetProject(queryClient, projectId);
      forgetAssistantProject(projectId);
    },
    onError: (error) => {
      if (isUnauthorized(error)) return;
      showError(error, t("toast.error"), t("toast.deleteFailed"));
    },
  });

  const handleDeleteProject = async () => {
    /* v8 ignore next */
    if (!selectedProject) return;
    await deleteProject.mutateAsync(selectedProject.id).catch(() => {
      // errors are surfaced via the mutation's onError toast
    });
  };

  if (isLoading) {
    return (
      <PageShell variant="centered">
        <PageSpinner />
      </PageShell>
    );
  }

  if (hasLoadError) {
    return (
      <PageShell variant="centered">
        <div role="alert" className="flex flex-col items-center gap-4 p-6 text-center">
          <AlertTriangle className="icon-lg text-muted-foreground" />
          <h1 className="font-display font-medium text-lg">{t("error.title")}</h1>
          <p className="text-muted-foreground max-w-sm">{t("error.description")}</p>
          <Button
            onClick={() => {
              // This button leaves for the spinner; <main> stays through it and into the page.
              document.getElementById("main-content")?.focus({ preventScroll: true });
              projectsQuery.refetch();
              invitationsQuery.refetch();
            }}
          >
            {tCommon("errors.retry")}
          </Button>
        </div>
      </PageShell>
    );
  }

  return (
    <PageShell>
        <PageHeader title={t("heading")} />
        <Tabs defaultValue="projects" className="space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <TabsList>
              <TabsTrigger value="projects">{t("tabs.myProjects")}</TabsTrigger>
              <TabsTrigger value="invitations" className="gap-2">
                {t("tabs.invitations")}
                {invitations.length > 0 && (
                  <Badge variant="secondary" className="ml-1 h-5 px-1.5">
                    {invitations.length}
                  </Badge>
                )}
              </TabsTrigger>
            </TabsList>

            <Button ref={newProjectButton} onClick={() => setCreateModalOpen(true)} className="gap-2">
              <Plus className="icon-sm" />
              {t("buttons.newProject")}
            </Button>
          </div>

          <TabsContent ref={projectsPanel} value="projects" className="space-y-6">
            {projects.length === 0 ? (
              <EmptyState
                icon={Inbox}
                title={t("empty.title")}
                description={t("empty.description")}
              >
                <Button onClick={() => setCreateModalOpen(true)} className="gap-2">
                  <Plus className="icon-sm" />
                  {t("empty.createFirst")}
                </Button>
              </EmptyState>
            ) : (
              <>
              {/* eslint-disable-next-line jsx-a11y-x/no-redundant-roles -- Safari drops the role of a list without markers */}
              <ul role="list" className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
                {projects.map((project) => (
                  <motion.li
                    key={project.id}
                    id={`project-${project.id}`}
                    {...cardFade}
                    whileHover={{ y: -4, transition: { duration: 0.2 } }}
                  >
                    <Card className="relative h-full hover:shadow-lg transition-shadow duration-300 cursor-pointer">
                      <CardContent className="p-6">
                        <div className="flex items-start justify-between gap-2 mb-3">
                          <h2 className="min-w-0 font-sans font-medium text-lg">
                            <Link
                              to={`/projects/${project.id}`}
                              className="hover:underline line-clamp-1 wrap-anywhere after:absolute after:inset-0 after:content-['']"
                            >
                              {project.name}
                            </Link>
                          </h2>
                          <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                              <Button variant="ghost" size="icon" className="h-8 w-8 shrink-0 relative z-10">
                                <MoreHorizontal className="icon-sm" />
                                <span className="sr-only">
                                  {t("dropdown.openMenuFor", { name: project.name })}
                                </span>
                              </Button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="end">
                              <DropdownMenuItem asChild>
                                <Link to={`/projects/${project.id}`}>
                                  {t("dropdown.viewProject")}
                                </Link>
                              </DropdownMenuItem>
                              {project.role === 'admin' && (
                                <>
                                  <DropdownMenuItem
                                    disabled={project.is_example}
                                    onSelect={() => {
                                      setSelectedProject(project);
                                      setInviteModalOpen(true);
                                    }}
                                    className={
                                      project.is_example
                                        ? "flex-col items-start gap-0.5 data-[disabled]:opacity-100"
                                        : undefined
                                    }
                                  >
                                    {project.is_example ? (
                                      <>
                                        {/* Only the label fades: faded, the reason below would be unreadable. */}
                                        <span className="opacity-50">{t("dropdown.inviteExpert")}</span>
                                        <span className="max-w-56 text-xs text-muted-foreground">
                                          {t("detail.exampleBanner.inviteReason")}
                                        </span>
                                      </>
                                    ) : (
                                      t("dropdown.inviteExpert")
                                    )}
                                  </DropdownMenuItem>
                                  <DropdownMenuSeparator />
                                  <DropdownMenuItem
                                    onClick={() => {
                                      setSelectedProject(project);
                                      setDeleteModalOpen(true);
                                    }}
                                    className="text-destructive"
                                  >
                                    {t("dropdown.deleteProject")}
                                  </DropdownMenuItem>
                                </>
                              )}
                            </DropdownMenuContent>
                          </DropdownMenu>
                        </div>
                        
                        <p className="text-sm text-muted-foreground mb-4 line-clamp-2 wrap-anywhere min-h-[2.5rem]">
                          {project.description || t("card.noDescription")}
                        </p>

                        <div className="text-xs text-muted-foreground mb-4 font-mono bg-muted px-2 py-1 rounded wrap-anywhere">
                          {t("card.scale")}: {project.scale_min}-{project.scale_max} {project.scale_unit}
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2 text-sm text-muted-foreground">
                            <Users className="icon-sm" />
                            <span>{t("card.expertCount", { count: project.member_count })}</span>
                          </div>
                          <div className="flex items-center gap-2">
                            {project.is_example && (
                              <Badge variant="outline">{t("card.exampleBadge")}</Badge>
                            )}
                            <Badge variant={project.role === 'admin' ? 'default' : 'secondary'}>
                              {project.role === 'admin' ? (
                                <><Key className="icon-sm mr-1" /> {t("roles.admin")}</>
                              ) : (
                                t("roles.expert")
                              )}
                            </Badge>
                          </div>
                        </div>
                      </CardContent>
                    </Card>
                  </motion.li>
                ))}
              </ul>
              {projectsQuery.hasNextPage && (
                <div className="flex justify-center pt-2">
                  <Button
                    variant="outline"
                    onClick={() => {
                      // fetchNextPage cancels a refetch in flight and would append to the
                      // stale pages.
                      if (projectsQuery.isFetching) return;
                      noteLoadMore();
                      projectsQuery.fetchNextPage();
                    }}
                    // Not disabled, which would drop the focus.
                    aria-disabled={projectsQuery.isFetching || undefined}
                    className="gap-2 aria-disabled:pointer-events-none aria-disabled:opacity-50"
                  >
                    {projectsQuery.isFetchingNextPage && (
                      <Loader2 className="icon-sm animate-spin" />
                    )}
                    {t("buttons.loadMore")}
                  </Button>
                </div>
              )}
              </>
            )}
          </TabsContent>

          <TabsContent ref={invitationsPanel} value="invitations" className="space-y-6">
            {invitations.length === 0 ? (
              <EmptyState
                icon={Mail}
                title={t("invitations.empty.title")}
                description={t("invitations.empty.description")}
              />
            ) : (
              <div className="space-y-4 max-w-2xl">
                <p className="text-muted-foreground">
                  {t("invitations.pending", { count: invitations.length })}
                </p>

                {/* eslint-disable-next-line jsx-a11y-x/no-redundant-roles -- Safari drops the role of a list without markers */}
                <ul role="list" className="space-y-4">
                {invitations.map((invitation) => (
                  <motion.li key={invitation.id} {...cardFade}>
                    <Card>
                      <CardContent className="p-6">
                        <div className="flex items-start gap-4">
                          <div className="w-10 h-10 rounded-full bg-primary/10 flex items-center justify-center shrink-0">
                            <Mail className="icon-md" />
                          </div>
                          
                          <div className="flex-1 min-w-0">
                            <h2 className="font-display font-medium text-lg mb-1 wrap-anywhere">
                              {invitation.project_name}
                            </h2>

                            <p className="text-sm text-muted-foreground mb-3 wrap-anywhere">
                              {t("invitations.invitedBy")}: {invitation.inviter_first_name} ({invitation.inviter_email})
                            </p>

                            {invitation.project_description && (
                              <p className="text-sm text-muted-foreground mb-3 italic wrap-anywhere">
                                "{invitation.project_description}"
                              </p>
                            )}

                            <div className="flex flex-wrap gap-4 text-xs text-muted-foreground mb-4">
                              <span className="wrap-anywhere font-mono bg-muted px-2 py-1 rounded">
                                {t("card.scale")}: {invitation.project_scale_min}-{invitation.project_scale_max} {invitation.project_scale_unit}
                              </span>
                              <span className="flex items-center gap-1">
                                <Users className="icon-sm" />
                                {t("card.expertCount", { count: invitation.current_experts_count })}
                              </span>
                              <span>
                                {t("invitations.invitedDate")}: {formatDate(invitation.invited_at, i18n.language)}
                              </span>
                            </div>

                            <div className="flex flex-wrap gap-3">
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => answerInvitation(declineInvitation.mutate, invitation.id)}
                              >
                                <span aria-hidden="true">{t("buttons.decline")}</span>
                                <span className="sr-only">
                                  {t("buttons.declineNamed", { name: invitation.project_name })}
                                </span>
                              </Button>
                              <Button
                                size="sm"
                                onClick={() => answerInvitation(acceptInvitation.mutate, invitation.id)}
                              >
                                <span aria-hidden="true">{t("buttons.accept")}</span>
                                <span className="sr-only">
                                  {t("buttons.acceptNamed", { name: invitation.project_name })}
                                </span>
                              </Button>
                            </div>
                          </div>
                        </div>
                      </CardContent>
                    </Card>
                  </motion.li>
                ))}
                </ul>
              </div>
            )}
          </TabsContent>
        </Tabs>

      <CreateProjectModal
        open={createModalOpen}
        onOpenChange={setCreateModalOpen}
        onSuccess={() => queryClient.invalidateQueries({ queryKey: queryKeys.projects })}
        // "Create your first project" leaves with the empty state.
        focusAfter={() => newProjectButton.current}
      />

      <InviteExpertModal
        open={inviteModalOpen}
        onOpenChange={setInviteModalOpen}
        projectId={selectedProject?.id}
        projectName={selectedProject?.name}
      />

      <DeleteConfirmModal
        open={deleteModalOpen}
        onOpenChange={setDeleteModalOpen}
        title={t("deleteModal.title")}
        description={t("deleteModal.description", { name: selectedProject?.name })}
        details={[
          t("deleteModal.details.opinions"),
          t("deleteModal.details.results"),
          t("deleteModal.details.invitations")
        ]}
        onConfirm={handleDeleteProject}
        confirmText={t("deleteModal.confirm")}
        loadingText={t("deleteModal.deleting")}
        focusAfter={() =>
          neighbourControl(document.getElementById(`project-${selectedProject?.id}`)) ??
          projectsPanel.current
        }
      />
    </PageShell>
  );
};

export default Projects;
