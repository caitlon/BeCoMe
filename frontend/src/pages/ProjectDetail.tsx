import "@/i18n/english/projects";
import { useState, useEffect, useId, useRef } from "react";
import { matchPath, useParams, Link, useNavigate } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import {
  ArrowLeft,
  Users,
  UserPlus,
  Trash2,
  LogOut,
  ChevronDown,
  ChevronUp,
  Info,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { useAssistantProjectScope, useForgetAssistantProject } from "@/components/assistant";
import { NotFoundState } from "@/components/NotFoundState";
import { PageSpinner } from "@/components/PageSpinner";
import { PageHeader } from "@/components/layout/PageHeader";
import { PageShell } from "@/components/layout/PageShell";
import { InviteExpertModal } from "@/components/modals/InviteExpertModal";
import { DeleteConfirmModal } from "@/components/modals/DeleteConfirmModal";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import {
  OpinionForm,
  OpinionFormOutput,
  OtherOpinionsTable,
  ResultsSection,
  ResultExportMenu,
  TeamTable,
  MemberProfileDialog,
  DeleteOpinionQuestion,
  RemoveMemberQuestion,
  RevokeInvitationQuestion,
  useOpinionForm,
} from "@/components/project";
import { useRefusal } from "@/components/forms/useRefusal";
import { api, HttpError } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";
import { describeError } from "@/lib/errorMessages";
import { dropGoneProject, forgetProject } from "@/lib/gone-projects";
import { fullName } from "@/lib/names";
import { Member, ProjectInvitation, ProjectWithRole } from "@/types/api";
import { useAuth } from "@/contexts/AuthContext";
import { useErrorToast } from "@/hooks/use-error-toast";
import { useToast } from "@/hooks/use-toast";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { useMediaQuery } from "@/hooks/use-media-query";
import { useSubmitOnce } from "@/hooks/use-submit-once";
import { useFocusAfterRetry } from "./projects-focus";

// The 404 answers already acted on. Outside the component: the query cache keeps the error
// after the page unmounts.
const forgottenErrors = new WeakSet<Error>();

/**
 * Whether the person is on the page of this project now. The address says it and the page does
 * not: a page that was left stays on screen until the next one has loaded.
 */
function isAtProject(projectId: string): boolean {
  return matchPath("/projects/:id", window.location.pathname)?.params.id?.toLowerCase() === projectId;
}

/** The answer to a save that was refused, dropped once the opinion it is about comes or goes. */
function useSaveRefusal(hasOpinion: boolean, describe: (error: unknown) => string) {
  const refusal = useRefusal(describe);
  const [hadOpinion, setHadOpinion] = useState(hasOpinion);
  if (hadOpinion !== hasOpinion) {
    setHadOpinion(hasOpinion);
    refusal.clear();
  }
  return refusal;
}

/** Names the page after its project. `ready` is false while it loads, and after a failed load until the redirect. */
function useProjectTitle(project: ProjectWithRole | null, ready: boolean) {
  const { t } = useTranslation();
  const withoutProject = ready ? t("pageTitle.notFound") : t("common.loading");
  useDocumentTitle(project ? t("pageTitle.projectDetail", { name: project.name }) : withoutProject, { ready });
}

const ProjectPage = ({ id }: { readonly id: string | undefined }) => {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { toast } = useToast();
  const showError = useErrorToast();
  const { t } = useTranslation("projects");
  const { t: tCommon } = useTranslation();

  const queryClient = useQueryClient();

  // Render one layout for the active breakpoint (lg = 1024px) instead of
  // mounting the desktop grid and the mobile tabs together and toggling CSS
  // visibility: a dual mount duplicates the opinion form, so a hidden copy
  // would own the input refs and steal error focus on submit.
  const isDesktop = useMediaQuery("(min-width: 1024px)");

  const [inviteModalOpen, setInviteModalOpen] = useState(false);
  const [deleteModalOpen, setDeleteModalOpen] = useState(false);
  const [leaveModalOpen, setLeaveModalOpen] = useState(false);
  const [teamOpen, setTeamOpen] = useState(true);
  // Crossing the breakpoint mounts the columns anew, so what the reader has opened is held here.
  const [openTab, setOpenTab] = useState("opinions");
  const [chart, setChart] = useState("landscape");
  const [showCalculations, setShowCalculations] = useState(false);
  const [showIndividual, setShowIndividual] = useState(false);
  const [profileMember, setProfileMember] = useState<Member | null>(null);

  const [transferTarget, setTransferTarget] = useState<Member | null>(null);
  const [removeModalOpen, setRemoveModalOpen] = useState(false);
  const [removeTarget, setRemoveTarget] = useState<Member | null>(null);
  const [revokeModalOpen, setRevokeModalOpen] = useState(false);
  const [revokeTarget, setRevokeTarget] = useState<ProjectInvitation | null>(null);
  // Held here, not in the form, which is mounted anew when the layout changes.
  const [deleteOpinionModalOpen, setDeleteOpinionModalOpen] = useState(false);
  const inviteReasonId = useId();

  /* v8 ignore next -- defensive fallback: id always provided by route params */
  const projectId = id ?? "";

  useAssistantProjectScope(id);
  const forgetAssistantProject = useForgetAssistantProject();

  const projectQuery = useQuery({
    queryKey: queryKeys.project(projectId),
    queryFn: () => api.getProject(projectId),
    enabled: !!id,
  });
  const opinionsQuery = useQuery({
    queryKey: queryKeys.projectOpinions(projectId),
    queryFn: () => api.getOpinions(projectId),
    enabled: !!id,
  });
  const resultQuery = useQuery({
    queryKey: queryKeys.projectResult(projectId),
    queryFn: () => api.getResult(projectId),
    enabled: !!id,
  });
  // Only one of the two layouts is mounted, and this is the part of it that holds the results.
  const resultsPart = useRef<HTMLDivElement>(null);
  const noteResultRetry = useFocusAfterRetry(resultQuery.isSuccess, resultsPart);
  const membersQuery = useQuery({
    queryKey: queryKeys.projectMembers(projectId),
    queryFn: () => api.getMembers(projectId),
    enabled: !!id,
  });
  // The invitation list is admin-only on the API; the role is unknown until the
  // project resolves, so the query stays disabled until then.
  const isAdmin = projectQuery.data?.role === "admin";
  const invitationsQuery = useQuery({
    queryKey: queryKeys.projectInvitations(projectId),
    queryFn: () =>
      api.getProjectInvitations(projectId).catch((error: unknown) => {
        // The role can change after the project was read (e.g. ownership
        // transferred); a forbidden response then means "none".
        if (error instanceof HttpError && error.status === 403) {
          return [] as ProjectInvitation[];
        }
        throw error;
      }),
    enabled: !!id && isAdmin,
  });

  // A deleted or left project is dropped from the cache only as the page goes: the toast renders
  // the page again while it is still on screen, and its queries would ask for the project anew.
  useEffect(
    () => () => {
      dropGoneProject(queryClient, projectId);
    },
    [projectId, queryClient],
  );

  const project = projectQuery.data ?? null;
  const opinions = opinionsQuery.data ?? [];
  const result = resultQuery.data ?? null;
  const members = membersQuery.data ?? [];
  const pendingInvitations = isAdmin ? (invitationsQuery.data ?? []) : [];
  // The result query counts toward the page spinner on its first load only: a retry
  // from the error state puts it back to pending, and that must not hide the page.
  // The same retry keeps the error on screen (loadFailed below) instead of the empty card.
  const resultFirstLoad = resultQuery.isPending && resultQuery.errorUpdatedAt === 0;
  const isLoading =
    projectQuery.isPending ||
    opinionsQuery.isPending ||
    resultFirstLoad ||
    membersQuery.isPending ||
    (isAdmin && invitationsQuery.isPending);
  // isLoadingError only: a failed background refetch keeps cached data on
  // screen and must not eject the user from the page. The result query is left
  // out on purpose: its failure is shown inside the results section, with a retry.
  const hasLoadError =
    projectQuery.isLoadingError ||
    opinionsQuery.isLoadingError ||
    membersQuery.isLoadingError ||
    invitationsQuery.isLoadingError;

  // A 404 on the project means it was deleted or the user is no longer a member (the API
  // answers both the same way), on the first load or on a refetch of a page already open. A
  // 403 does not mean lost access here: this route needs membership only, no admin level, so a
  // 403 comes only from the origin lock. Once per failure: neither a later change of the
  // forget callback nor the page opened anew on the cached error may clear a conversation
  // started since.
  const projectError = projectQuery.error;
  useEffect(() => {
    if (
      projectError instanceof HttpError &&
      projectError.status === 404 &&
      !forgottenErrors.has(projectError)
    ) {
      forgottenErrors.add(projectError);
      forgetAssistantProject(projectId);
    }
  }, [projectError, projectId, forgetAssistantProject]);

  useProjectTitle(project, !isLoading && !hasLoadError);

  useEffect(() => {
    if (hasLoadError) {
      toast({
        title: t("toast.error"),
        description: t("toast.loadProjectFailed"),
        variant: "destructive",
      });
      navigate("/projects");
    }
  }, [hasLoadError, toast, navigate, t]);

  const myOpinion = opinions.find((o) => o.user_id === user?.id);
  const opinionForm = useOpinionForm(project, myOpinion);
  const saveRefusal = useSaveRefusal(!!myOpinion, (error) =>
    describeError(error, tCommon, t("toast.saveFailed")),
  );
  const otherOpinions = opinions.filter((o) => o.user_id !== user?.id);
  const profileOpinion = profileMember
    ? opinions.find((o) => o.user_id === profileMember.user_id) ?? null
    : null;

  const invalidateProject = () =>
    queryClient.invalidateQueries({ queryKey: queryKeys.project(projectId) });

  // The project is gone for this person, who may have left its page while the request ran.
  const isGone = useRef(false);
  const leaveGoneProject = () => {
    isGone.current = true;
    forgetProject(queryClient, projectId);
    forgetAssistantProject(projectId);
    if (isAtProject(projectId)) navigate("/projects");
  };
  // Back, pressed before the next page has come, returns to this one without rendering it: the
  // router sees no change.
  useEffect(() => {
    const leaveOnReturn = () => {
      if (isGone.current && isAtProject(projectId)) navigate("/projects");
    };
    window.addEventListener("popstate", leaveOnReturn);
    return () => window.removeEventListener("popstate", leaveOnReturn);
  }, [navigate, projectId]);

  // False once this page has gone. The project can be open again then, in a page of its own.
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const saveOpinion = useMutation({
    mutationFn: (values: OpinionFormOutput) =>
      api.createOrUpdateOpinion(projectId, {
        position: values.position,
        lower_bound: values.lower,
        peak: values.peak,
        upper_bound: values.upper,
      }),
    onSuccess: () => {
      toast({ title: t("toast.opinionSaved") });
      invalidateProject();
    },
    // This runs after the page has gone too. A toast tells what no strip on screen can: the page
    // left, or the form behind another tab.
    onError: (error) => {
      const onPage = mounted.current && isAtProject(projectId);
      if (onPage) saveRefusal.refuse(error);
      if (!onPage || (!isDesktop && openTab !== "opinions")) {
        showError(error, t("toast.error"), t("toast.saveFailed"));
      }
    },
  });

  // Holds back a second press that lands before the first one has been drawn.
  const { isLoading: isSaving, run: handleSaveOpinion } = useSubmitOnce(
    async (values: OpinionFormOutput) => {
      await saveOpinion.mutateAsync(values).catch(() => {
        // The mutation's onError tells it.
      });
    },
  );

  const handleDeleteProject = async () => {
    try {
      await api.deleteProject(projectId);
      toast({ title: t("toast.projectDeleted") });
      leaveGoneProject();
    } catch {
      toast({
        title: t("toast.error"),
        description: t("toast.deleteFailed"),
        variant: "destructive",
      });
    }
  };

  const handleLeaveProject = async () => {
    try {
      await api.leaveProject(projectId);
      toast({ title: t("toast.leftProject") });
      leaveGoneProject();
    } catch (error) {
      showError(error, t("toast.error"), t("toast.leaveProjectFailed"));
      // The role may be stale after a transfer or removal in another session.
      invalidateProject();
    }
  };

  const handleTransferOwnership = async () => {
    /* v8 ignore next -- defensive guard: target is always set when invoked */
    if (!transferTarget) return;
    try {
      await api.transferOwnership(projectId, transferTarget.user_id);
      toast({ title: t("toast.ownershipTransferred") });
      setTransferTarget(null);
      invalidateProject();
    } catch {
      toast({
        title: t("toast.error"),
        description: t("toast.transferOwnershipFailed"),
        variant: "destructive",
      });
    }
  };

  if (isLoading) {
    return (
      <PageShell variant="centered">
        <PageSpinner />
      </PageShell>
    );
  }

  // Loading is over and there is still no project: the redirect in the
  // hasLoadError effect above has not landed yet, or the id resolved to
  // nothing. Either way, show the not-found screen rather than a blank page.
  if (!project) {
    return <NotFoundState />;
  }

  const resultsErrorFallback = (
    <Card>
      <CardContent className="py-16 text-center">
        <p className="text-muted-foreground">{t("detail.resultsError")}</p>
      </CardContent>
    </Card>
  );

  // Single instances shared between the desktop grid and the mobile tabs. Only
  // one layout mounts at a time, so each block renders exactly once.
  const opinionsColumn = (
    <div className="space-y-6">
      <OpinionForm
        form={opinionForm}
        project={project}
        myOpinion={myOpinion}
        isSaving={isSaving}
        refusal={saveRefusal}
        onSubmit={handleSaveOpinion}
        onDelete={() => setDeleteOpinionModalOpen(true)}
      />
      <OtherOpinionsTable opinions={otherOpinions} members={members} currentUserId={user?.id} />
    </div>
  );

  const resultsColumn = (
    <ErrorBoundary fallback={resultsErrorFallback}>
      <ResultsSection
        result={result}
        project={project}
        showIndividual={showIndividual}
        setShowIndividual={setShowIndividual}
        chart={chart}
        setChart={setChart}
        showCalculations={showCalculations}
        setShowCalculations={setShowCalculations}
        opinions={opinions}
        loadFailed={resultQuery.isError || (resultQuery.isPending && resultQuery.errorUpdatedAt > 0)}
        onRetry={() => {
          noteResultRetry();
          void resultQuery.refetch();
        }}
      />
    </ErrorBoundary>
  );

  const teamTable = (
    <TeamTable
      members={members}
      pendingInvitations={pendingInvitations}
      isAdmin={isAdmin}
      currentUserId={user?.id}
      selectedMemberId={profileMember?.user_id}
      onRemove={(member) => {
        setRemoveTarget(member);
        setRemoveModalOpen(true);
      }}
      onRevokeInvitation={(invitation) => {
        setRevokeTarget(invitation);
        setRevokeModalOpen(true);
      }}
      onTransfer={(member) => setTransferTarget(member)}
      onMemberClick={(member) => setProfileMember(member)}
    />
  );

  return (
    <PageShell>
        {/* Breadcrumb */}
        <div className="mb-6">
          <Link
            to="/projects"
            className="inline-flex items-center gap-2 text-muted-foreground hover:text-foreground transition-colors"
          >
            <ArrowLeft className="icon-sm" />
            {t("detail.projects")}
          </Link>
        </div>

        <PageHeader title={project.name} description={project.description ?? undefined}>
          <div className="flex flex-wrap items-center gap-4">
            <span className="font-mono text-sm bg-muted px-3 py-1 rounded">
              {t("detail.scale")}: {project.scale_min}-{project.scale_max} {project.scale_unit}
            </span>
            {isAdmin && (
              <div className="flex gap-2">
                {/* aria-disabled rather than disabled: a disabled button leaves the tab
                    order, which would put its description out of reach of the keyboard. */}
                <Button
                  variant="outline"
                  size="sm"
                  className={
                    project.is_example
                      ? "gap-2 opacity-50 cursor-not-allowed"
                      : "gap-2"
                  }
                  aria-disabled={project.is_example || undefined}
                  aria-describedby={project.is_example ? inviteReasonId : undefined}
                  onClick={() => {
                    if (!project.is_example) setInviteModalOpen(true);
                  }}
                >
                  <UserPlus className="icon-sm" />
                  {t("detail.inviteExperts")}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  className="gap-2 text-destructive hover:text-destructive"
                  onClick={() => setDeleteModalOpen(true)}
                >
                  <Trash2 className="icon-sm" />
                  {t("detail.delete")}
                </Button>
              </div>
            )}
            {project.role === "expert" && (
              <Button
                variant="outline"
                size="sm"
                className="gap-2 text-destructive hover:text-destructive"
                onClick={() => setLeaveModalOpen(true)}
              >
                <LogOut className="icon-sm" />
                {t("leaveProject.button")}
              </Button>
            )}
            {result && opinions.length > 0 && (
              <div className="ml-auto">
                <ResultExportMenu project={project} />
              </div>
            )}
          </div>
        </PageHeader>

        {project.is_example && (
          <Alert className="mb-6">
            <Info className="icon-sm" />
            <AlertTitle>{t("detail.exampleBanner.title")}</AlertTitle>
            <AlertDescription>
              {t("detail.exampleBanner.body")}
              {isAdmin && (
                <>
                  {" "}
                  <span id={inviteReasonId}>{t("detail.exampleBanner.inviteReason")}</span>
                </>
              )}
            </AlertDescription>
          </Alert>
        )}

        {isDesktop ? (
          <>
            {/* Main Content - Two Columns on Desktop */}
            <div className="grid grid-cols-2 gap-8">
              {/* Left Column - Opinions */}
              {opinionsColumn}

              {/* Right Column - Results */}
              <div ref={resultsPart} tabIndex={-1} className="space-y-6 outline-hidden">
                {resultsColumn}
              </div>
            </div>

            {/* Team Section - Desktop Collapsible */}
            <div className="mt-8">
              <Collapsible open={teamOpen} onOpenChange={setTeamOpen}>
                <CollapsibleTrigger asChild>
                  <Button
                    variant="ghost"
                    className="w-full justify-between p-4 h-auto bg-muted rounded-lg hover:bg-muted/70"
                  >
                    <span className="flex items-center gap-2">
                      <Users className="icon-sm" />
                      {t("detail.teamMembers", { count: members.length })}
                    </span>
                    {teamOpen ? (
                      <ChevronUp className="icon-sm" />
                    ) : (
                      <ChevronDown className="icon-sm" />
                    )}
                  </Button>
                </CollapsibleTrigger>
                <CollapsibleContent>{teamTable}</CollapsibleContent>
              </Collapsible>
            </div>
          </>
        ) : (
          /* Mobile - Tabs */
          <Tabs value={openTab} onValueChange={setOpenTab} className="space-y-6">
            <TabsList className="w-full">
              <TabsTrigger value="opinions" className="flex-1">
                {t("detail.opinions")}
              </TabsTrigger>
              <TabsTrigger value="results" className="flex-1">
                {t("detail.results")}
              </TabsTrigger>
              <TabsTrigger value="team" className="flex-1">
                {t("detail.team")}
              </TabsTrigger>
            </TabsList>

            <TabsContent value="opinions">{opinionsColumn}</TabsContent>

            <TabsContent ref={resultsPart} value="results">
              {resultsColumn}
            </TabsContent>

            <TabsContent value="team">{teamTable}</TabsContent>
          </Tabs>
        )}

      <InviteExpertModal
        open={inviteModalOpen}
        onOpenChange={setInviteModalOpen}
        projectId={project.id}
        projectName={project.name}
      />

      <DeleteConfirmModal
        open={deleteModalOpen}
        onOpenChange={setDeleteModalOpen}
        title={t("deleteModal.title")}
        description={t("deleteModal.description", { name: project.name })}
        details={[
          t("deleteModal.details.opinions", { count: opinions.length }),
          t("deleteModal.details.results"),
          t("deleteModal.details.invitations"),
        ]}
        onConfirm={handleDeleteProject}
      />

      <DeleteConfirmModal
        open={leaveModalOpen}
        onOpenChange={setLeaveModalOpen}
        title={t("leaveProject.title")}
        description={t("leaveProject.description")}
        onConfirm={handleLeaveProject}
        confirmText={t("leaveProject.confirm")}
        loadingText={t("leaveProject.leaving")}
      />

      <RemoveMemberQuestion
        projectId={projectId}
        member={removeTarget}
        open={removeModalOpen}
        onOpenChange={setRemoveModalOpen}
        onSettled={() => void invalidateProject()}
      />

      <RevokeInvitationQuestion
        projectId={projectId}
        invitation={revokeTarget}
        open={revokeModalOpen}
        onOpenChange={setRevokeModalOpen}
        onSettled={() => void invalidateProject()}
      />

      <DeleteOpinionQuestion
        projectId={projectId}
        open={deleteOpinionModalOpen}
        onOpenChange={setDeleteOpinionModalOpen}
        onSettled={() => void invalidateProject()}
      />

      <DeleteConfirmModal
        open={!!transferTarget}
        onOpenChange={(open) => !open && setTransferTarget(null)}
        title={t("transferOwnership.title")}
        description={t("transferOwnership.description", {
          name: transferTarget
            ? fullName(transferTarget.first_name, transferTarget.last_name)
            : "",
        })}
        onConfirm={handleTransferOwnership}
        confirmText={t("transferOwnership.confirm")}
        loadingText={t("transferOwnership.transferring")}
        // The crown button leaves with the role; the member's name stays.
        focusAfter={() =>
          document.getElementById(`member-${transferTarget?.user_id}`)?.querySelector("button") ??
          null
        }
      />

      <MemberProfileDialog
        member={profileMember}
        opinion={profileOpinion}
        onOpenChange={(open) => !open && setProfileMember(null)}
      />
    </PageShell>
  );
};

const ProjectDetail = () => {
  // The API takes an id typed in capitals too. The assistant compares ids, so the page has one form.
  const id = useParams<{ id: string }>().id?.toLowerCase();
  // A page of its own for each project: what was typed, opened or sent in one stays with it.
  return <ProjectPage key={id} id={id} />;
};

export default ProjectDetail;
