'use client';

import React, { useState, useEffect } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { useApp, useProject } from '@/context/AppContext';
import { Button, Card, CardHeader, CardTitle, CardContent, Badge, Table, TableHead, TableBody, TableRow, TableHead2, TableCell, Alert } from '@/components/ui';
import { formatCurrency } from '@/lib/utils';
import { Sparkles, Check, RefreshCw, ArrowRight, Package } from 'lucide-react';
import { api, QuotationDraftResult } from '@/lib/api';

export default function RecommendationsPage() {
  const params = useParams();
  const router = useRouter();
  const projectId = params.id as string;
  const project = useProject(projectId);
  const { dispatch, logAudit } = useApp();

  const [isGenerating, setIsGenerating] = useState(false);
  const [aiDraftResult, setAiDraftResult] = useState<QuotationDraftResult | null>(null);
  const [accepted, setAccepted] = useState(false);

  const buildReqSpecs = () => {
    const specs: Record<string, any> = {};
    if (project) {
      project.requirements.forEach((r) => {
        specs[r.key || r.label.toLowerCase().replace(/\s+/g, '_')] = r.value;
      });
      const doorQtyReq = project.requirements.find((r) => r.key === 'doorQuantity' || r.key === 'door_count');
      const match = doorQtyReq ? String(doorQtyReq.value).match(/\b(\d+)\b/) : null;
      const parsedFromReq = match ? parseInt(match[1], 10) : NaN;
      const actualQty =
        project.estimatedDoorQuantity && project.estimatedDoorQuantity > 0
          ? project.estimatedDoorQuantity
          : !Number.isNaN(parsedFromReq) && parsedFromReq > 0
          ? parsedFromReq
          : undefined;
      if (actualQty) {
        specs.doorQuantity = actualQty;
        specs.door_count = actualQty;
      } else {
        delete specs.doorQuantity;
        delete specs.door_count;
      }
      if (project.datasetSummary) {
        specs.datasetSummary = project.datasetSummary;
      }
    }
    return specs;
  };

  useEffect(() => {
    let active = true;
    async function fetchAiDraft() {
      if (!project || !project.backendEnquiryId) return;
      setIsGenerating(true);
      const res = await api.generateQuotation(project.backendEnquiryId, 'full', buildReqSpecs());
      if (active) {
        if (res) setAiDraftResult(res);
        setIsGenerating(false);
      }
    }
    fetchAiDraft();
    return () => {
      active = false;
    };
  }, [project?.id, project?.backendEnquiryId]);

  if (!project) return null;

  const handleRegenerate = async () => {
    if (!project.backendEnquiryId) return;
    setIsGenerating(true);
    const res = await api.generateQuotation(project.backendEnquiryId, 'full', buildReqSpecs());
    if (res) {
      setAiDraftResult(res);
      setAccepted(false);
    }
    setIsGenerating(false);
  };

  const handleAcceptGenerated = () => {
    const selection = aiDraftResult?.quotation_draft?.product_selection || [];
    if (selection.length === 0) {
      router.push(`/projects/${projectId}/pricing`);
      return;
    }

    const mappedProducts = selection.map((item: any) => ({
      productId: String(item.product_id),
      productCode: item.sku || `PRD-${item.product_id}`,
      productName: item.product_name,
      description: item.product_name,
      quantity: item.quantity || 1,
      supplierId: String(item.supplier_id || ''),
      supplierName: item.supplier_name || 'Supplier',
      unitPrice: Number(item.unit_price || 0),
      currency: 'AED',
      availability: 'Available' as const,
      status: 'Included' as const,
    }));

    dispatch({
      type: 'UPDATE_PROJECT',
      payload: {
        id: projectId,
        updates: {
          selectedProducts: mappedProducts,
          status: 'Pricing',
        },
      },
    });
    dispatch({ type: 'RECALCULATE_PRICING', payload: { projectId } });
    logAudit({
      action: 'Accepted Quotation Draft Products',
      category: 'Recommendation',
      projectId,
      projectName: project.name,
      details: `Applied ${mappedProducts.length} real supplier catalog products to project pricing.`,
      status: 'Success',
    });
    setAccepted(true);
    router.push(`/projects/${projectId}/pricing`);
  };

  const selection = aiDraftResult?.quotation_draft?.product_selection || [];
  const pricing = aiDraftResult?.quotation_draft?.pricing;

  return (
    <div className="space-y-6">
      {/* Top Banner */}
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-lg font-bold text-slate-800 flex items-center gap-2">
            <Sparkles className="h-5 w-5 text-purple-600" />
            AI Product Recommendations &amp; Quotation Draft
          </h3>
          <p className="text-sm text-slate-500 mt-0.5">
            Generated from live Supabase supplier price lists &bull; Currency: AED (Dirhams)
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button onClick={handleRegenerate} variant="outline" size="sm" isLoading={isGenerating} className="gap-1.5">
            <RefreshCw className="h-3.5 w-3.5 text-purple-600" /> Regenerate Quotation Draft
          </Button>
        </div>
      </div>

      {!project.backendEnquiryId && (
        <Alert variant="warning" title="No Backend Enquiry Linked">
          Create a new project from the Projects page so it links to a Supabase enquiry for live quotation generation.
        </Alert>
      )}

      {aiDraftResult && (
        <Alert variant="info" title={`FastAPI Proposal Engine (${aiDraftResult.quotation_draft.mode || aiDraftResult.draft_status})`}>
          <div className="text-xs space-y-1">
            <p className="font-semibold text-purple-900">{aiDraftResult.quotation_draft.quotation_draft}</p>
            {aiDraftResult.quotation_draft.llm_note && (
              <p className="text-amber-700 font-medium">{aiDraftResult.quotation_draft.llm_note}</p>
            )}
            <div className="flex items-center gap-4 text-slate-600 pt-1">
              <span>Material Cost: <strong>{formatCurrency(pricing?.material_cost || 0)}</strong></span>
              <span>Labor Allowance: <strong>{formatCurrency(pricing?.labor_cost || 0)}</strong></span>
              <span>Estimated Total: <strong className="text-emerald-700">{formatCurrency(pricing?.total_price || 0)}</strong></span>
            </div>
          </div>
        </Alert>
      )}

      {/* Live Generated Product Selection Table */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <div>
            <CardTitle className="flex items-center gap-2">
              <Package className="h-4 w-4 text-purple-600" />
              Generated Quotation Line Items ({selection.length})
            </CardTitle>
            <p className="text-xs text-slate-500 mt-0.5">
              Real products and prices fetched from Supabase `products` &amp; `suppliers` tables.
            </p>
          </div>
          <Button
            onClick={handleAcceptGenerated}
            disabled={isGenerating || selection.length === 0}
            className="gap-2 bg-purple-600 hover:bg-purple-700 text-white"
          >
            {accepted ? <Check className="h-4 w-4" /> : <ArrowRight className="h-4 w-4" />}
            Accept &amp; Proceed to Pricing
          </Button>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHead>
              <tr>
                <TableHead2>Product Name</TableHead2>
                <TableHead2>SKU</TableHead2>
                <TableHead2>Supplier</TableHead2>
                <TableHead2>Qty</TableHead2>
                <TableHead2>Unit Price (AED)</TableHead2>
                <TableHead2>Subtotal (AED)</TableHead2>
              </tr>
            </TableHead>
            <TableBody>
              {isGenerating ? (
                <TableRow>
                  <TableCell colSpan={6} className="text-center py-8 text-slate-500">
                    Generating quotation draft from live supplier catalog...
                  </TableCell>
                </TableRow>
              ) : selection.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={6} className="text-center py-8 text-slate-400">
                    No generated items yet. Click &quot;Regenerate Quotation Draft&quot; above.
                  </TableCell>
                </TableRow>
              ) : (
                selection.map((item: any, idx: number) => (
                  <TableRow key={`${item.product_id}-${idx}`}>
                    <TableCell>
                      <span className="font-medium text-slate-800">{item.product_name}</span>
                    </TableCell>
                    <TableCell>
                      <span className="text-xs font-mono bg-slate-100 px-1.5 py-0.5 rounded text-slate-600">
                        {item.sku || `ID-${item.product_id}`}
                      </span>
                    </TableCell>
                    <TableCell>
                      <Badge variant="neutral">{item.supplier_name || 'Supplier'}</Badge>
                    </TableCell>
                    <TableCell>{item.quantity}</TableCell>
                    <TableCell>{formatCurrency(item.unit_price || 0)}</TableCell>
                    <TableCell className="font-semibold text-slate-900">
                      {formatCurrency(item.subtotal ?? (item.quantity || 1) * (item.unit_price || 0))}
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}
