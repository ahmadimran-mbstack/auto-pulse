"use client";

import * as React from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertTriangle, PlusIcon, Trash2, Upload } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  deleteBrandLogo,
  fetchBrandLogoBlobUrl,
  getBrandDetails,
  updateBrandDetails,
  uploadBrandLogo,
} from "@/lib/customization";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { FileDropzone, type ActiveUploadItem } from "@/components/app/FileDropzone";
import { Section } from "@/components/app/Section";
import { urlAddSchema, type UrlAddValues } from "@/lib/customization-schemas";
import { DocumentRow } from "./DocumentRow";
import type { DocumentSummary } from "@/types/customization";

interface BusinessSectionProps {
  docs: DocumentSummary[];
  businessMention: "never" | "natural" | "often";
  onBusinessMentionChange: (val: "never" | "natural" | "often") => void;
  onAddUrl: (values: UrlAddValues) => Promise<void>;
  onUpload: (files: File[]) => void;
  onToggleEnabled: (doc: DocumentSummary, enabled: boolean) => void;
  onInspect: (doc: DocumentSummary) => void;
  onReprocess: (doc: DocumentSummary) => void;
  onDelete: (doc: DocumentSummary) => void;
  isUploading: boolean;
  activeUploads?: ActiveUploadItem[];
}

export function BusinessSection({
  docs,
  businessMention,
  onBusinessMentionChange,
  onAddUrl,
  onUpload,
  onToggleEnabled,
  onInspect,
  onReprocess,
  onDelete,
  isUploading,
  activeUploads,
}: BusinessSectionProps) {
  const form = useForm<UrlAddValues>({
    resolver: zodResolver(urlAddSchema),
    defaultValues: { url: "", title: "" },
  });

  const urlDocs = docs.filter((d) => d.source_type === "url");
  const fileDocs = docs.filter((d) => d.source_type !== "url");

  const handleUrlSubmit = form.handleSubmit(async (values) => {
    await onAddUrl(values);
    form.reset();
  });

  const brandQuery = useQuery({
    queryKey: ["customization", "brand"],
    queryFn: getBrandDetails,
  });
  const brand = brandQuery.data;

  const [brandName, setBrandName] = React.useState("");
  const [websiteUrl, setWebsiteUrl] = React.useState("");
  const [primaryColor, setPrimaryColor] = React.useState("");
  const [secondaryColor, setSecondaryColor] = React.useState("");
  const [logoPreviewUrl, setLogoPreviewUrl] = React.useState<string | null>(null);
  const logoInputRef = React.useRef<HTMLInputElement | null>(null);
  const queryClient = useQueryClient();

  React.useEffect(() => {
    if (!brand) return;
    setBrandName(brand.brand_name || "");
    setWebsiteUrl(brand.website_url || brand.domain || "");
    setPrimaryColor(brand.primary_color || "");
    setSecondaryColor(brand.secondary_color || "");
  }, [brand]);

  React.useEffect(() => {
    let active = true;
    let objUrl: string | null = null;
    if (brand?.has_logo) {
      fetchBrandLogoBlobUrl().then((u) => {
        if (!active) {
          if (u) URL.revokeObjectURL(u);
          return;
        }
        objUrl = u;
        setLogoPreviewUrl(u);
      });
    } else {
      setLogoPreviewUrl(null);
    }
    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [brand?.has_logo, brand?.logo_url]);

  const saveBrandMutation = useMutation({
    mutationFn: () =>
      updateBrandDetails({
        brand_name: brandName,
        website_url: websiteUrl,
        primary_color: primaryColor,
        secondary_color: secondaryColor,
      }),
    onSuccess: () => {
      toast.success("Brand details saved");
      queryClient.invalidateQueries({ queryKey: ["customization", "brand"] });
    },
    onError: (err: Error) => toast.error(err.message || "Failed to save brand details"),
  });

  const uploadLogoMutation = useMutation({
    mutationFn: (file: File) => uploadBrandLogo(file),
    onSuccess: () => {
      toast.success("Logo uploaded");
      queryClient.invalidateQueries({ queryKey: ["customization", "brand"] });
    },
    onError: (err: Error) => toast.error(err.message || "Failed to upload logo"),
  });

  const deleteLogoMutation = useMutation({
    mutationFn: deleteBrandLogo,
    onSuccess: () => {
      toast.success("Logo removed");
      setLogoPreviewUrl(null);
      queryClient.invalidateQueries({ queryKey: ["customization", "brand"] });
    },
    onError: (err: Error) => toast.error(err.message || "Failed to remove logo"),
  });

  const handleLogoFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) {
      toast.error("Logo must be 2 MB or smaller.");
      return;
    }
    const lower = file.name.toLowerCase();
    if (lower.endsWith(".svg") || file.type === "image/svg+xml") {
      toast.error("SVG logos are not allowed. Use PNG, JPG, or WebP.");
      return;
    }
    uploadLogoMutation.mutate(file);
  };

  return (
    <div className="space-y-6">
      {brand?.brand_warning && (
        <div className="flex flex-col gap-3 rounded-lg border border-amber-500/30 bg-amber-500/10 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2.5 text-sm text-foreground">
            <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-500" />
            <span>{brand.brand_warning.message}</span>
          </div>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => document.getElementById("brand-details-section")?.scrollIntoView({ behavior: "smooth" })}
          >
            {brand.brand_warning.action_label}
          </Button>
        </div>
      )}

      <Section
        id="brand-details-section"
        title="Brand Details"
        description="Used to style generated post images with your logo, colors, brand name, and clean website domain."
      >
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="brand-name-input">Brand name</Label>
              <Input
                id="brand-name-input"
                placeholder="Your Company"
                value={brandName}
                onChange={(e) => setBrandName(e.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="brand-website-input">
                Website {brand?.domain ? <span className="text-xs text-muted-foreground">({brand.domain})</span> : null}
              </Label>
              <Input
                id="brand-website-input"
                placeholder="yourcompany.com"
                value={websiteUrl}
                onChange={(e) => setWebsiteUrl(e.target.value)}
              />
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="brand-primary-color">Primary color (#RRGGBB)</Label>
              <div className="flex items-center gap-2">
                <input
                  type="color"
                  aria-label="Primary color picker"
                  value={/^#[0-9A-Fa-f]{6}$/.test(primaryColor) ? primaryColor : "#2F80FF"}
                  onChange={(e) => setPrimaryColor(e.target.value.toUpperCase())}
                  className="h-9 w-11 cursor-pointer rounded border border-border bg-transparent p-0.5"
                />
                <Input
                  id="brand-primary-color"
                  placeholder="#2F80FF"
                  value={primaryColor}
                  onChange={(e) => setPrimaryColor(e.target.value)}
                />
              </div>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="brand-secondary-color">Secondary color (optional, #RRGGBB)</Label>
              <div className="flex items-center gap-2">
                <input
                  type="color"
                  aria-label="Secondary color picker"
                  value={/^#[0-9A-Fa-f]{6}$/.test(secondaryColor) ? secondaryColor : "#77ACFF"}
                  onChange={(e) => setSecondaryColor(e.target.value.toUpperCase())}
                  className="h-9 w-11 cursor-pointer rounded border border-border bg-transparent p-0.5"
                />
                <Input
                  id="brand-secondary-color"
                  placeholder="Optional tint"
                  value={secondaryColor}
                  onChange={(e) => setSecondaryColor(e.target.value)}
                />
              </div>
            </div>
          </div>

          <div className="space-y-2">
            <Label>Brand logo (PNG, JPG, or WebP, max 2 MB)</Label>
            <input
              ref={logoInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="hidden"
              onChange={handleLogoFileChange}
            />
            <div className="flex flex-wrap items-center gap-4">
              {logoPreviewUrl ? (
                <div className="flex h-16 items-center rounded-md border border-border bg-black/90 px-3">
                  <img src={logoPreviewUrl} alt="Brand logo preview" className="max-h-12 w-auto object-contain" />
                </div>
              ) : (
                <div className="flex h-16 w-32 items-center justify-center rounded-md border border-dashed border-border text-xs text-muted-foreground">
                  No logo
                </div>
              )}
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={uploadLogoMutation.isPending}
                  onClick={() => logoInputRef.current?.click()}
                >
                  <Upload className="mr-1.5 size-3.5" />
                  {brand?.has_logo ? "Replace logo" : "Upload logo"}
                </Button>
                {brand?.has_logo && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    disabled={deleteLogoMutation.isPending}
                    onClick={() => deleteLogoMutation.mutate()}
                  >
                    <Trash2 className="mr-1.5 size-3.5" />
                    Remove
                  </Button>
                )}
              </div>
            </div>
          </div>

          <div className="flex justify-end">
            <Button
              type="button"
              disabled={saveBrandMutation.isPending}
              onClick={() => saveBrandMutation.mutate()}
            >
              {saveBrandMutation.isPending ? "Saving..." : "Save brand details"}
            </Button>
          </div>
        </div>
      </Section>

      <Section
        title="Business URLs"
        description="Add your website, product pages, or about page. AutoPulse extracts verified facts and terminology."
      >
        <form onSubmit={handleUrlSubmit} className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-[1fr_200px_auto] sm:items-end">
            <div className="space-y-1.5">
              <Label htmlFor="biz-url">Website URL</Label>
              <Input
                id="biz-url"
                placeholder="https://yourcompany.com/about"
                {...form.register("url")}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="biz-url-title">Label (optional)</Label>
              <Input
                id="biz-url-title"
                placeholder="Product page"
                {...form.register("title")}
              />
            </div>
            <Button type="submit" disabled={form.formState.isSubmitting}>
              <PlusIcon className="size-4 mr-1.5" />
              Add URL
            </Button>
          </div>
          {form.formState.errors.url && (
            <p className="text-xs text-status-danger-fg">{form.formState.errors.url.message}</p>
          )}
        </form>

        {urlDocs.length > 0 && (
          <div className="mt-4 space-y-2">
            {urlDocs.map((doc) => (
              <DocumentRow
                key={doc.id}
                doc={doc}
                onToggleEnabled={onToggleEnabled}
                onInspect={onInspect}
                onReprocess={onReprocess}
                onDelete={onDelete}
              />
            ))}
          </div>
        )}
      </Section>

      <Section
        id="business-documents-section"
        title="Business documents"
        description="Upload pitch decks (exported to PDF), one-pagers, case studies, or product docs."
      >
        <div className="space-y-4">
          <FileDropzone
            onFilesSelected={onUpload}
            disabled={isUploading}
            activeUploads={activeUploads}
            label="Drop business documents here or click to upload"
            hint="PDF, DOCX, MD, or TXT · Max 10 MB · Up to 20 documents"
          />

          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between rounded-lg border border-border bg-card p-4">
            <div>
              <p className="text-sm font-medium text-foreground">Business mention frequency</p>
              <p className="text-xs text-muted-foreground">
                Controls how often the agent references your product or company in posts.
              </p>
            </div>
            <Select value={businessMention} onValueChange={(v) => onBusinessMentionChange(v as "never" | "natural" | "often")}>
              <SelectTrigger className="w-44">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="natural">Natural fit (default)</SelectItem>
                <SelectItem value="often">Mention often</SelectItem>
                <SelectItem value="never">Background only</SelectItem>
              </SelectContent>
            </Select>
          </div>

          {fileDocs.length === 0 ? (
            <p className="text-sm text-muted-foreground py-4 text-center border border-dashed border-border rounded-lg">
              No business documents uploaded yet.
            </p>
          ) : (
            <div className="space-y-2">
              {fileDocs.map((doc) => (
                <DocumentRow
                  key={doc.id}
                  doc={doc}
                  onToggleEnabled={onToggleEnabled}
                  onInspect={onInspect}
                  onReprocess={onReprocess}
                  onDelete={onDelete}
                />
              ))}
            </div>
          )}
        </div>
      </Section>
    </div>
  );
}
