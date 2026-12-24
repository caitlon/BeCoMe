import { useId } from "react";
import { useTranslation } from "react-i18next";
import { Avatar, AvatarImage, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Separator } from "@/components/ui/separator";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Member, Opinion } from "@/types/api";
import { formatDate } from "@/lib/formatDate";
import { fullName, initials } from "@/lib/names";

interface MemberProfileDialogProps {
  member: Member | null;
  opinion: Opinion | null;
  onOpenChange: (open: boolean) => void;
}

export const MemberProfileDialog = ({
  member,
  opinion,
  onOpenChange,
}: MemberProfileDialogProps) => {
  const { t, i18n } = useTranslation("projects");
  const { t: tCommon } = useTranslation();
  const opinionLabelId = useId();

  if (!member) return null;

  const name = fullName(member.first_name, member.last_name);

  return (
    <Dialog open={!!member} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader className="items-center text-center">
          <Avatar className="h-20 w-20 mb-2">
            {member.photo_url && (
              <AvatarImage src={member.photo_url} alt={name} />
            )}
            <AvatarFallback className="text-xl">{initials(member.first_name, member.last_name)}</AvatarFallback>
          </Avatar>
          <DialogTitle className="text-xl font-normal">{name}</DialogTitle>
          <div className="flex flex-col items-center gap-1">
            <Badge
              variant={member.role === "admin" ? "default" : "secondary"}
              aria-hidden="true"
            >
              {t(`roles.${member.role}`)}
            </Badge>
          </div>
          <DialogDescription className="sr-only">
            {t("memberProfile.dialogDescription")}
          </DialogDescription>
        </DialogHeader>

        <Separator />

        {/* A grid item is as wide as its content unless told otherwise, and a wide table would push
            the dialog past the edge of the screen instead of scrolling. */}
        <div className="min-w-0 space-y-4">
          {opinion?.position && (
            <div>
              <p className="text-sm text-muted-foreground">
                {t("memberProfile.position")}
              </p>
              <p className="font-medium">{opinion.position}</p>
            </div>
          )}

          <div>
            <p id={opinionLabelId} className="text-sm text-muted-foreground mb-2">
              {t("memberProfile.opinion")}
            </p>
            {opinion ? (
              <Table aria-labelledby={opinionLabelId} className="[&_:is(th,td)]:px-2">
                <TableHeader>
                  <TableRow>
                    <TableHead className="text-center">{tCommon("fuzzy.lower")}</TableHead>
                    <TableHead className="text-center">{tCommon("fuzzy.peak")}</TableHead>
                    <TableHead className="text-center">{tCommon("fuzzy.upper")}</TableHead>
                    <TableHead className="text-center">{tCommon("fuzzy.centroid")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  <TableRow>
                    <TableCell className="text-center font-mono">{opinion.lower_bound.toFixed(2)}</TableCell>
                    <TableCell className="text-center font-mono">{opinion.peak.toFixed(2)}</TableCell>
                    <TableCell className="text-center font-mono">{opinion.upper_bound.toFixed(2)}</TableCell>
                    <TableCell className="text-center font-mono font-medium">{opinion.centroid.toFixed(2)}</TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            ) : (
              <p className="text-sm text-muted-foreground italic">
                {t("memberProfile.noOpinion")}
              </p>
            )}
          </div>

          <div>
            <p className="text-sm text-muted-foreground">
              {t("memberProfile.joined")}
            </p>
            <p className="text-sm">
              {formatDate(member.joined_at, i18n.language)}
            </p>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
};
