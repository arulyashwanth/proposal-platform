'use client';

import React, { useState, useEffect } from 'react';
import { AppShell } from '@/components/layout/AppShell';
import { Button, Card, Table, TableHead, TableBody, TableRow, TableHead2, TableCell, Badge } from '@/components/ui';
import { formatFileSize, formatDate } from '@/lib/utils';
import { FileText, Search, CheckCircle2 } from 'lucide-react';
import { api, ApiKnowledgeDocument } from '@/lib/api';

export default function DocumentLibraryPage() {
  const [docs, setDocs] = useState<ApiKnowledgeDocument[]>([]);
  const [search, setSearch] = useState('');
  const [supplierFilter, setSupplierFilter] = useState('All');

  useEffect(() => {
    async function loadDocs() {
      const res = await api.getKnowledgeDocuments();
      if (res && res.documents) {
        setDocs(res.documents);
      }
    }
    loadDocs();
  }, []);

  const suppliers = ['All', ...Array.from(new Set(docs.map((d) => d.supplier)))];

  const filtered = docs.filter((d) => {
    const q = search.toLowerCase();
    return (
      (!search || d.filename.toLowerCase().includes(q) || d.supplier.toLowerCase().includes(q)) &&
      (supplierFilter === 'All' || d.supplier === supplierFilter)
    );
  });

  return (
    <AppShell
      breadcrumbs={[{ label: 'Knowledge', href: '/knowledge' }, { label: 'Document Library' }]}
      title="Document Library"
    >
      <div className="p-6 max-w-screen-2xl mx-auto space-y-6">
        <div className="flex items-center justify-between">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-lg font-semibold text-slate-800">Document Library</h2>
              <span className="flex items-center gap-1 text-[11px] bg-emerald-50 text-emerald-700 border border-emerald-200 px-2 py-0.5 rounded-full font-medium">
                <CheckCircle2 className="h-3 w-3" /> Real Supplier Catalog Files
              </span>
            </div>
            <p className="text-sm text-slate-500 mt-0.5">{docs.length} supplier price list &amp; catalog files indexed from backend/DATA</p>
          </div>
        </div>

        <Card>
          <div className="px-5 py-3 border-b border-slate-100 flex items-center gap-3">
            <div className="flex items-center gap-2 bg-slate-50 border border-slate-200 rounded px-3 py-1.5 flex-1 max-w-xs">
              <Search className="h-3.5 w-3.5 text-slate-400" />
              <input
                type="text"
                placeholder="Search document name or supplier..."
                className="bg-transparent text-sm text-slate-700 placeholder:text-slate-400 focus:outline-none w-full"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
            <select
              value={supplierFilter}
              onChange={(e) => setSupplierFilter(e.target.value)}
              className="text-xs border border-slate-200 rounded px-2 py-1.5 bg-white text-slate-600 focus:outline-none"
            >
              {suppliers.map((s) => <option key={s}>{s}</option>)}
            </select>
          </div>

          <Table>
            <TableHead>
              <tr>
                <TableHead2>Document Name</TableHead2>
                <TableHead2>Supplier</TableHead2>
                <TableHead2>Type</TableHead2>
                <TableHead2>Size</TableHead2>
                <TableHead2>Modified Date</TableHead2>
                <TableHead2>Rows Extracted</TableHead2>
                <TableHead2>Status</TableHead2>
              </tr>
            </TableHead>
            <TableBody>
              {filtered.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={7} className="text-center py-8 text-slate-400">
                    No documents found.
                  </TableCell>
                </TableRow>
              ) : (
                filtered.map((d) => (
                  <TableRow key={d.id}>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <FileText className="h-4 w-4 text-blue-600 shrink-0" />
                        <span className="font-semibold text-slate-800">{d.filename}</span>
                      </div>
                    </TableCell>
                    <TableCell>
                      <span className="text-xs font-medium text-slate-700">{d.supplier}</span>
                    </TableCell>
                    <TableCell>
                      <Badge variant="neutral">{d.type}</Badge>
                    </TableCell>
                    <TableCell>
                      <span className="text-xs text-slate-500">{formatFileSize(d.size)}</span>
                    </TableCell>
                    <TableCell>
                      <span className="text-xs text-slate-500">{formatDate(d.uploadDate)}</span>
                    </TableCell>
                    <TableCell>
                      <span className="text-xs font-semibold text-slate-700">{d.rowsExtracted.toLocaleString()}</span>
                    </TableCell>
                    <TableCell>
                      <Badge variant={d.rowsExtracted > 0 ? 'success' : 'neutral'}>{d.status}</Badge>
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </Card>
      </div>
    </AppShell>
  );
}
