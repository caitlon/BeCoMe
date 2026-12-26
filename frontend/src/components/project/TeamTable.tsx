import { useId } from "react";
import { useTranslation } from "react-i18next";
import { Crown, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Avatar, AvatarImage, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  TableRowHeader,
} from "@/components/ui/table";
import { Member, ProjectInvitation } from "@/types/api";
import { formatDate } from "@/lib/formatDate";
import { fullName, initials } from "@/lib/names";
import { NoDataCell } from "./NoDataCell";

interface TeamTableProps {
  members: Member[];
  pendingInvitations: ProjectInvitation[];
  isAdmin: boolean;
  currentUserId?: string;
  selectedMemberId?: string;
  onRemove: (member: Member) => void;
  onRevokeInvitation?: (invitation: ProjectInvitation) => void;
  onTransfer: (member: Member) => void;
  onMemberClick: (member: Member) => void;
}

export const TeamTable = ({
  members,
  pendingInvitations,
  isAdmin,
  currentUserId,
  selectedMemberId,
  onRemove,
  onRevokeInvitation,
  onTransfer,
  onMemberClick,
}: TeamTableProps) => {
  const { t, i18n } = useTranslation("projects");
  const { t: tCommon } = useTranslation();
  const profileHintId = useId();

  return (
    <Card>
      <CardContent className="pt-6">
        <Table>
          <TableCaption className="sr-only">{tCommon("a11y.teamMembers")}</TableCaption>
          <TableHeader>
            <TableRow>
              <TableHead>{t("team.name")}</TableHead>
              {isAdmin && <TableHead>{t("team.email")}</TableHead>}
              <TableHead>{t("team.role")}</TableHead>
              <TableHead>{t("team.joined")}</TableHead>
              {isAdmin && (
                <TableHead>
                  <span className="sr-only">{t("team.actions")}</span>
                </TableHead>
              )}
            </TableRow>
          </TableHeader>
          <TableBody>
            {members.map((member) => {
              const name = fullName(member.first_name, member.last_name);
              return (
                <TableRow
                  key={member.user_id}
                  id={`member-${member.user_id}`}
                  className="cursor-pointer hover:bg-muted/50 transition-colors"
                  onClick={(e) => {
                    // A click beside the name focuses nothing, and the profile needs
                    // an element to give the focus back to.
                    e.currentTarget.querySelector("button")?.focus({ preventScroll: true });
                    onMemberClick(member);
                  }}
                >
                  <TableRowHeader className="font-medium">
                    <div className="flex items-center gap-2">
                      <Avatar className="h-7 w-7" aria-hidden="true">
                        {member.photo_url && (
                          <AvatarImage src={member.photo_url} alt="" />
                        )}
                        <AvatarFallback className="text-xs">
                          {initials(member.first_name, member.last_name)}
                        </AvatarFallback>
                      </Avatar>
                      {/* The row click is a mouse convenience; this button is the one
                          keyboard and screen-reader route to the profile. It is named by the
                          person alone, because its name is the name of the row too. */}
                      <button
                        type="button"
                        className="cursor-pointer rounded-sm text-left ring-offset-background hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
                        aria-describedby={profileHintId}
                        aria-current={selectedMemberId === member.user_id ? "true" : undefined}
                        onClick={(e) => {
                          e.stopPropagation();
                          onMemberClick(member);
                        }}
                      >
                        {name}
                      </button>
                    </div>
                  </TableRowHeader>
                  {isAdmin && (
                    <TableCell className="text-muted-foreground">
                      {member.email}
                    </TableCell>
                  )}
                  <TableCell>
                    <Badge
                      variant={member.role === "admin" ? "default" : "secondary"}
                    >
                      {t(`roles.${member.role}`)}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-muted-foreground">
                    {formatDate(member.joined_at, i18n.language)}
                  </TableCell>
                  {isAdmin && (
                    <TableCell>
                      {member.role !== "admin" &&
                        member.user_id !== currentUserId && (
                          <div className="flex items-center justify-end gap-1">
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-8 w-8"
                              onClick={(e) => {
                                e.stopPropagation();
                                onTransfer(member);
                              }}
                              aria-label={t("team.transferOwnershipLabel", { name })}
                            >
                              <Crown className="icon-sm" />
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-8 w-8 text-destructive hover:text-destructive"
                              onClick={(e) => {
                                e.stopPropagation();
                                onRemove(member);
                              }}
                              aria-label={tCommon("a11y.removeTeamMember", { name })}
                            >
                              <X className="icon-sm" />
                            </Button>
                          </div>
                        )}
                    </TableCell>
                  )}
                </TableRow>
              );
            })}
            {pendingInvitations.map((inv) => {
              const name = fullName(inv.invitee_first_name, inv.invitee_last_name);
              return (
                <TableRow key={inv.id} id={`invitation-${inv.id}`}>
                  <TableRowHeader className="font-medium text-muted-foreground">
                    <div className="flex items-center gap-2">
                      <Avatar className="h-7 w-7" aria-hidden="true">
                        <AvatarFallback className="text-xs">
                          {initials(inv.invitee_first_name, inv.invitee_last_name)}
                        </AvatarFallback>
                      </Avatar>
                      <span>{name}</span>
                    </div>
                  </TableRowHeader>
                  {isAdmin && (
                    <TableCell className="text-muted-foreground">
                      {inv.invitee_email}
                    </TableCell>
                  )}
                  <TableCell>
                    <Badge variant="outline" className="text-muted-foreground">
                      {t("roles.invited")}
                    </Badge>
                  </TableCell>
                  <NoDataCell />
                  {isAdmin && (
                    <TableCell>
                      {onRevokeInvitation && (
                        <div className="flex items-center justify-end">
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-8 w-8 text-destructive hover:text-destructive"
                            onClick={() => onRevokeInvitation(inv)}
                            aria-label={tCommon("a11y.revokeInvitation", { name })}
                          >
                            <X className="icon-sm" />
                          </Button>
                        </div>
                      )}
                    </TableCell>
                  )}
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
        <span id={profileHintId} hidden>
          {t("memberProfile.viewProfile")}
        </span>
      </CardContent>
    </Card>
  );
};
