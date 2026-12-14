import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Shield, AlertTriangle, Clock, CheckCircle, Eye, Users, Package, FileText, Wrench, ImageIcon, BookOpen, HardDrive, Sparkles, Check, X, History, ChevronDown } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { reports, reviews, products, schematics, firmware, componentSuggestions, recipes, productImages, componentImages, componentDatasheets } from '../api/endpoints';
import type { ProductFilters, Report, UserReview } from '../types';
import Pagination from '../components/Pagination';
import ResolveReportModal from '../components/moderation/ResolveReportModal';
import UserReviewPanel from '../components/moderation/UserReviewPanel';
import { parseApiError } from '../utils/formErrors';
import { PRODUCT_CATEGORIES } from '../utils/constants';
import clsx from 'clsx';
import ProductRequestsPanel from '../components/ProductRequestsPanel';
import ImportReviewPanel from '../components/moderation/ImportReviewPanel';
import ReviewViewer from '../components/moderation/ReviewViewer';
import DecisionHistory from '../components/moderation/DecisionHistory';
import {
  type Decision, type PendingItem, type PendingType, decide, undoApproval, itemDate, itemKey, itemThumbnail, itemTitle, itemUser, typeBadgeColors, typeIcons,
} from '../components/moderation/pendingItems';

type PendingComponentImage = Extract<PendingItem, { type: 'component_image' }>['data'];

const reportStatusColors: Record<string, string> = {
  pending: 'border-cyber-yellow/50 text-cyber-yellow',
  investigating: 'border-cyber-cyan/50 text-cyber-cyan',
  resolved_valid: 'border-cyber-green/50 text-cyber-green',
  resolved_invalid: 'border-cyber-pink/50 text-cyber-pink',
  dismissed: 'border-gray-600 text-gray-500',
};

const reviewStatusColors: Record<string, string> = {
  pending: 'border-cyber-yellow/50 text-cyber-yellow',
  in_progress: 'border-cyber-cyan/50 text-cyber-cyan',
  cleared: 'border-cyber-green/50 text-cyber-green',
  warning_issued: 'border-cyber-yellow/50 text-cyber-yellow',
  restricted: 'border-orange-400/50 text-orange-400',
  suspended: 'border-red-500/50 text-red-500',
};

function formatDate(dateStr: string) {
  return new Date(dateStr).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export default function Moderation() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const [selectedReport, setSelectedReport] = useState<Report | null>(null);
  const [selectedReviewId, setSelectedReviewId] = useState<string | null>(null);

  const tab = searchParams.get('tab') || 'pending';
  const status = searchParams.get('status') || '';
  const reason = searchParams.get('reason') || '';
  const page = parseInt(searchParams.get('page') || '1', 10);

  // Access control
  if (!user?.is_moderator && !user?.is_staff) {
    return (
      <div className="py-20 text-center">
        <Shield className="h-16 w-16 text-gray-600 mx-auto mb-4" />
        <h2 className="font-display text-2xl text-white mb-2">{t('moderation.access_denied')}</h2>
        <p className="text-gray-500">{t('moderation.access_denied_desc')}</p>
      </div>
    );
  }

  const updateFilter = (key: string, value: string) => {
    const newParams = new URLSearchParams(searchParams);
    if (value) {
      newParams.set(key, value);
    } else {
      newParams.delete(key);
    }
    if (key !== 'page') newParams.delete('page');
    setSearchParams(newParams);
  };

  const goToPage = (newPage: number) => {
    const newParams = new URLSearchParams(searchParams);
    if (newPage > 1) {
      newParams.set('page', String(newPage));
    } else {
      newParams.delete('page');
    }
    setSearchParams(newParams);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  return (
    <div className="py-8">
      <div className="mx-auto max-w-screen-2xl px-4">
        {/* Header */}
        <div className="mb-8">
          <h1 className="font-display text-3xl font-bold text-white mb-2">
            MODERATION <span className="text-cyber-yellow">DASHBOARD</span>
          </h1>
          <p className="text-gray-400 font-mono text-sm">Review reports and manage user reviews</p>
        </div>

        {/* Tabs */}
        <div className="flex gap-1 mb-6 border-b border-cyber-light/30">
          <button
            onClick={() => updateFilter('tab', 'pending')}
            className={clsx(
              'px-4 py-3 font-mono text-sm border-b-2 transition-colors flex items-center gap-2',
              tab === 'pending'
                ? 'border-cyber-yellow text-cyber-yellow'
                : 'border-transparent text-gray-500 hover:text-gray-300'
            )}
          >
            <Package className="h-4 w-4" />
            {t('moderation.tab_pending')}
          </button>
          <button
            onClick={() => updateFilter('tab', 'reviews')}
            className={clsx(
              'px-4 py-3 font-mono text-sm border-b-2 transition-colors flex items-center gap-2',
              tab === 'reviews'
                ? 'border-cyber-yellow text-cyber-yellow'
                : 'border-transparent text-gray-500 hover:text-gray-300'
            )}
          >
            <Users className="h-4 w-4" />
            {t('moderation.tab_reviews')}
          </button>
          <button
            onClick={() => updateFilter('tab', 'reports')}
            className={clsx(
              'px-4 py-3 font-mono text-sm border-b-2 transition-colors flex items-center gap-2',
              tab === 'reports'
                ? 'border-cyber-yellow text-cyber-yellow'
                : 'border-transparent text-gray-500 hover:text-gray-300'
            )}
          >
            <AlertTriangle className="h-4 w-4" />
            {t('moderation.tab_reports')}
          </button>
          <button
            onClick={() => updateFilter('tab', 'imports')}
            className={clsx(
              'px-4 py-3 font-mono text-sm border-b-2 transition-colors flex items-center gap-2',
              tab === 'imports'
                ? 'border-cyber-yellow text-cyber-yellow'
                : 'border-transparent text-gray-500 hover:text-gray-300'
            )}
          >
            <CheckCircle className="h-4 w-4" />
            {t('moderation.tab_imports')}
          </button>
        </div>

        {tab === 'pending' ? (
          <PendingContentTab />
        ) : tab === 'reviews' ? (
          <ReviewsTab
            status={status}
            page={page}
            updateFilter={updateFilter}
            goToPage={goToPage}
            onReview={setSelectedReviewId}
          />
        ) : tab === 'imports' ? (
          <ImportReviewPanel />
        ) : tab === 'reports' ? (
          <ReportsTab
            status={status}
            reason={reason}
            page={page}
            updateFilter={updateFilter}
            goToPage={goToPage}
            onReview={setSelectedReport}
          />
        ) : null}
      </div>

      {/* Modals */}
      {selectedReport && (
        <ResolveReportModal
          isOpen={true}
          onClose={() => setSelectedReport(null)}
          report={selectedReport}
        />
      )}
      {selectedReviewId && (
        <UserReviewPanel
          isOpen={true}
          onClose={() => setSelectedReviewId(null)}
          reviewId={selectedReviewId}
        />
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Reports Tab                                                        */
/* ------------------------------------------------------------------ */

interface ReportsTabProps {
  status: string;
  reason: string;
  page: number;
  updateFilter: (key: string, value: string) => void;
  goToPage: (page: number) => void;
  onReview: (report: Report) => void;
}

function ReportsTab({ status, reason, page, updateFilter, goToPage, onReview }: ReportsTabProps) {
  const { t } = useTranslation();
  const pageSize = 20;

  const { data: statsData } = useQuery({
    queryKey: ['reportStats'],
    queryFn: reports.stats,
  });

  const { data, isLoading } = useQuery({
    queryKey: ['reports', { status, reason, page }],
    queryFn: () => reports.list({ status: status || undefined, reason: reason || undefined, page }),
  });

  const totalPages = data ? Math.ceil(data.count / pageSize) : 0;

  return (
    <>
      {/* Stats bar */}
      {statsData && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 mb-6">
          <StatCard label={t('moderation.status_pending')} value={statsData.pending} color="text-cyber-yellow" icon={Clock} />
          <StatCard label="TOTAL" value={statsData.total} color="text-gray-400" icon={AlertTriangle} />
          <StatCard label="VALID" value={statsData.resolved_valid} color="text-cyber-green" icon={CheckCircle} />
          <StatCard label="INVALID" value={statsData.resolved_invalid} color="text-cyber-pink" icon={AlertTriangle} />
        </div>
      )}

      {/* Filters */}
      <div className="card-cyber p-4 mb-6">
        <div className="flex flex-col sm:flex-row gap-4">
          <select
            value={status}
            onChange={(e) => updateFilter('status', e.target.value)}
            className="input-cyber appearance-none"
          >
            <option value="">{t('moderation.all_statuses')}</option>
            <option value="pending">{t('moderation.status_pending')}</option>
            <option value="investigating">{t('moderation.status_investigating')}</option>
            <option value="resolved_valid">{t('moderation.status_resolved_valid')}</option>
            <option value="resolved_invalid">{t('moderation.status_resolved_invalid')}</option>
            <option value="dismissed">{t('moderation.status_dismissed')}</option>
          </select>
          <select
            value={reason}
            onChange={(e) => updateFilter('reason', e.target.value)}
            className="input-cyber appearance-none"
          >
            <option value="">{t('moderation.all_reasons')}</option>
            <option value="incorrect_info">{t('moderation.reason_incorrect')}</option>
            <option value="duplicate">{t('moderation.reason_duplicate')}</option>
            <option value="spam">{t('moderation.reason_spam')}</option>
            <option value="inappropriate">{t('moderation.reason_inappropriate')}</option>
            <option value="copyright">{t('moderation.reason_copyright')}</option>
            <option value="other">{t('moderation.reason_other')}</option>
          </select>
        </div>
      </div>

      {/* Results */}
      {isLoading ? (
        <div className="text-center py-12 text-gray-500">Loading reports...</div>
      ) : data && data.results.length > 0 ? (
        <>
          <div className="text-sm text-gray-500 font-mono mb-4">{t('moderation.count_reports', { count: data.count })}</div>

          {/* Table */}
          <div className="overflow-x-auto card-cyber">
            <table className="w-full">
              <thead>
                <tr className="border-b border-cyber-light/30">
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_reporter')}</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_reported')}</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_reason')}</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500 hidden md:table-cell">{t('moderation.col_content')}</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500 hidden lg:table-cell">{t('moderation.col_date')}</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_status')}</th>
                  <th className="text-right px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_actions')}</th>
                </tr>
              </thead>
              <tbody>
                {data.results.map((report: Report) => (
                  <tr key={report.id} className="border-b border-cyber-light/10 hover:bg-cyber-light/5 transition-colors">
                    <td className="px-4 py-3 text-sm text-white">{report.reporter?.username || '?'}</td>
                    <td className="px-4 py-3 text-sm text-gray-300">{report.reported_user?.username || 'N/A'}</td>
                    <td className="px-4 py-3 text-sm text-cyber-yellow">{report.reason_display}</td>
                    <td className="px-4 py-3 text-sm text-gray-500 hidden md:table-cell">{report.content_type_name}</td>
                    <td className="px-4 py-3 text-sm text-gray-500 font-mono hidden lg:table-cell">{formatDate(report.created_at)}</td>
                    <td className="px-4 py-3">
                      <span className={clsx(
                        'px-2 py-0.5 text-xs font-mono border',
                        reportStatusColors[report.status] || 'border-gray-600 text-gray-500'
                      )}>
                        {report.status_display}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right">
                      {['pending', 'investigating'].includes(report.status) ? (
                        <button
                          onClick={() => onReview(report)}
                          className="text-cyber-cyan hover:text-white text-sm font-mono flex items-center gap-1 ml-auto transition-colors"
                        >
                          <Eye className="h-4 w-4" />
                          {t('moderation.btn_review')}
                        </button>
                      ) : (
                        <button
                          onClick={() => onReview(report)}
                          className="text-gray-600 hover:text-gray-400 text-sm font-mono flex items-center gap-1 ml-auto transition-colors"
                        >
                          <Eye className="h-4 w-4" />
                          {t('moderation.btn_view')}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {totalPages > 1 && (
            <Pagination
              currentPage={page}
              totalPages={totalPages}
              onPageChange={goToPage}
              color="cyan"
              className="mt-8"
            />
          )}
        </>
      ) : (
        <div className="text-center py-20">
          <CheckCircle className="h-16 w-16 text-cyber-green/30 mx-auto mb-4" />
          <h3 className="font-display text-xl text-white mb-2">{t('moderation.no_reports')}</h3>
          <p className="text-gray-500">No reports match the current filters.</p>
        </div>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Reviews Tab                                                        */
/* ------------------------------------------------------------------ */

interface ReviewsTabProps {
  status: string;
  page: number;
  updateFilter: (key: string, value: string) => void;
  goToPage: (page: number) => void;
  onReview: (id: string) => void;
}

function ReviewsTab({ status, page, updateFilter, goToPage, onReview }: ReviewsTabProps) {
  const { t } = useTranslation();
  const pageSize = 20;

  const { data, isLoading } = useQuery({
    queryKey: ['userReviews', { status, page }],
    queryFn: () => reviews.list({ status: status || undefined, page }),
  });

  const totalPages = data ? Math.ceil(data.count / pageSize) : 0;

  return (
    <>
      {/* Filters */}
      <div className="card-cyber p-4 mb-6">
        <select
          value={status}
          onChange={(e) => updateFilter('status', e.target.value)}
          className="input-cyber appearance-none"
        >
          <option value="">{t('moderation.all_statuses')}</option>
          <option value="pending">{t('moderation.status_pending')}</option>
          <option value="in_progress">In Progress</option>
          <option value="cleared">Cleared</option>
          <option value="warning_issued">Warning Issued</option>
          <option value="restricted">Restricted</option>
          <option value="suspended">Suspended</option>
        </select>
      </div>

      {/* Results */}
      {isLoading ? (
        <div className="text-center py-12 text-gray-500">Loading user reviews...</div>
      ) : data && data.results.length > 0 ? (
        <>
          <div className="text-sm text-gray-500 font-mono mb-4">{data.count} reviews found</div>

          <div className="overflow-x-auto card-cyber">
            <table className="w-full">
              <thead>
                <tr className="border-b border-cyber-light/30">
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_user')}</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_type')}</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_strikes')}</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500 hidden md:table-cell">{t('moderation.col_created')}</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_status')}</th>
                  <th className="text-right px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_actions')}</th>
                </tr>
              </thead>
              <tbody>
                {data.results.map((review: UserReview) => (
                  <tr key={review.id} className="border-b border-cyber-light/10 hover:bg-cyber-light/5 transition-colors">
                    <td className="px-4 py-3 text-sm text-white">{review.user.username}</td>
                    <td className="px-4 py-3 text-sm text-gray-400">{review.review_type_display}</td>
                    <td className="px-4 py-3 text-sm text-cyber-pink font-mono">{review.trigger_report_count}</td>
                    <td className="px-4 py-3 text-sm text-gray-500 font-mono hidden md:table-cell">{formatDate(review.created_at)}</td>
                    <td className="px-4 py-3">
                      <span className={clsx(
                        'px-2 py-0.5 text-xs font-mono border',
                        reviewStatusColors[review.status] || 'border-gray-600 text-gray-500'
                      )}>
                        {review.status_display}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button
                        onClick={() => onReview(review.id)}
                        className="text-cyber-cyan hover:text-white text-sm font-mono flex items-center gap-1 ml-auto transition-colors"
                      >
                        <Eye className="h-4 w-4" />
                        {['pending', 'in_progress'].includes(review.status) ? t('moderation.btn_review') : t('moderation.btn_view')}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {totalPages > 1 && (
            <Pagination
              currentPage={page}
              totalPages={totalPages}
              onPageChange={goToPage}
              color="cyan"
              className="mt-8"
            />
          )}
        </>
      ) : (
        <div className="text-center py-20">
          <Shield className="h-16 w-16 text-cyber-green/30 mx-auto mb-4" />
          <h3 className="font-display text-xl text-white mb-2">{t('moderation.no_reviews')}</h3>
          <p className="text-gray-500">No user reviews match the current filters.</p>
        </div>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Pending Content Tab                                                */
/* ------------------------------------------------------------------ */

type ContentFilter = 'all' | 'products' | 'schematics' | 'firmware' | 'component_suggestions' | 'recipes' | 'images' | 'component_images' | 'datasheets' | 'product_requests';

// a loaded list of 100 is fetched again once fewer than this are left undecided
const REFILL_AT = 20;
const pendingListKeys: Record<PendingType, string> = {
  product: 'pendingProducts', schematic: 'pendingSchematics', firmware: 'pendingFirmware',
  component_suggestion: 'pendingComponentSuggestions', recipe: 'pendingRecipes', image: 'pendingImages',
  component_image: 'pendingComponentImages', datasheet: 'pendingDatasheets',
};
const countKeyOf = {
  product: 'products', schematic: 'schematics', firmware: 'firmware', component_suggestion: 'component_suggestions',
  recipe: 'recipes', image: 'images', component_image: 'component_images', datasheet: 'datasheets',
} as const satisfies Record<PendingType, string>;

// this tab's decisions, kept for the browser tab's session so an approval can be undone later
const HISTORY_KEY = 'moderation.history';
const HISTORY_MAX = 100;

function readHistory(): Decision[] {
  try {
    const raw = sessionStorage.getItem(HISTORY_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
}

function PendingContentTab() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [contentFilter, setContentFilter] = useState<ContentFilter>('all');
  const [searchParams, setSearchParams] = useSearchParams();
  // the queue loads the first hundred pending products; ?category= reaches the ones behind them (and is a link to share)
  const productCategory = searchParams.get('category') || '';
  const setProductCategory = (category: string) => setSearchParams((prev) => {
    const next = new URLSearchParams(prev);
    if (category) next.set('category', category); else next.delete('category');
    return next;
  });
  const categoryLabel = (value: string) => PRODUCT_CATEGORIES.find((c) => c.value === value)?.label || value;
  const [actionError, setActionError] = useState<string | null>(null);
  const [viewer, setViewer] = useState<{ key: string; rejecting: boolean } | null>(null);
  // decided items leave the list at once; key -> its type and when it was decided
  const [decided, setDecided] = useState<Map<string, { type: PendingType; at: number }>>(() => new Map());
  const [history, setHistory] = useState<Decision[]>(readHistory);
  const [showHistory, setShowHistory] = useState(false);
  // approvals undone in this session: back in the list before (or without) a refetch
  const [restored, setRestored] = useState<PendingItem[]>([]);
  const closeViewer = useCallback(() => setViewer(null), []);

  useEffect(() => {
    try {
      sessionStorage.setItem(HISTORY_KEY, JSON.stringify(history));
    } catch {
      // the history just doesn't survive a reload
    }
  }, [history]);

  const { data: counts, dataUpdatedAt: countsAt } = useQuery({
    queryKey: ['pendingCounts'],
    queryFn: products.pendingCounts,
  });

  const { data: pendingProducts, isLoading: loadingProducts } = useQuery({
    queryKey: ['pendingProducts', productCategory],
    queryFn: () => products.list({ is_approved: 'false', page_size: 100, ...(productCategory ? { category: productCategory } : {}) } as ProductFilters),
    enabled: contentFilter === 'all' || contentFilter === 'products',
  });

  const { data: pendingSchematics, isLoading: loadingSchematics } = useQuery({
    queryKey: ['pendingSchematics'],
    queryFn: () => schematics.list({ is_approved: 'false', page_size: 100 }),
    enabled: contentFilter === 'all' || contentFilter === 'schematics',
  });

  const { data: pendingFirmware, isLoading: loadingFirmware } = useQuery({
    queryKey: ['pendingFirmware'],
    queryFn: () => firmware.list({ is_approved: 'false', page_size: 100 }),
    enabled: contentFilter === 'all' || contentFilter === 'firmware',
  });

  const { data: pendingComponentSuggestions, isLoading: loadingComponentSuggestions } = useQuery({
    queryKey: ['pendingComponentSuggestions'],
    queryFn: () => componentSuggestions.list({ is_approved: 'false', page_size: 100 }),
    enabled: contentFilter === 'all' || contentFilter === 'component_suggestions',
  });

  const { data: pendingRecipes, isLoading: loadingRecipes } = useQuery({
    queryKey: ['pendingRecipes'],
    queryFn: () => recipes.list({ is_approved: 'false', page_size: 100 }),
    enabled: contentFilter === 'all' || contentFilter === 'recipes',
  });

  const { data: pendingImages, isLoading: loadingImages } = useQuery({
    queryKey: ['pendingImages'],
    queryFn: () => productImages.list({ is_approved: 'false', page_size: 100 }),
    enabled: contentFilter === 'all' || contentFilter === 'images',
  });

  const { data: pendingComponentImages, isLoading: loadingComponentImages } = useQuery({
    queryKey: ['pendingComponentImages'],
    queryFn: () => componentImages.list({ is_approved: 'false', page_size: 100 }),
    enabled: contentFilter === 'all' || contentFilter === 'component_images',
  });

  const { data: pendingDatasheets, isLoading: loadingDatasheets } = useQuery({
    queryKey: ['pendingDatasheets'],
    queryFn: () => componentDatasheets.list({ is_approved: 'false', page_size: 100 }),
    enabled: contentFilter === 'all' || contentFilter === 'datasheets',
  });

  // Merge items into a unified list
  const items: PendingItem[] = [];
  if (contentFilter === 'all' || contentFilter === 'products') {
    (pendingProducts?.results || []).forEach((p) => items.push({ type: 'product', data: p }));
  }
  if (contentFilter === 'all' || contentFilter === 'schematics') {
    (pendingSchematics?.results || []).forEach((s) => items.push({ type: 'schematic', data: s }));
  }
  if (contentFilter === 'all' || contentFilter === 'firmware') {
    (pendingFirmware?.results || []).forEach((f) => items.push({ type: 'firmware', data: f }));
  }
  if (contentFilter === 'all' || contentFilter === 'component_suggestions') {
    (pendingComponentSuggestions?.results || []).forEach((cs) => items.push({ type: 'component_suggestion', data: cs }));
  }
  if (contentFilter === 'all' || contentFilter === 'recipes') {
    (pendingRecipes?.results || []).forEach((r) => items.push({ type: 'recipe', data: r }));
  }
  if (contentFilter === 'all' || contentFilter === 'images') {
    (pendingImages?.results || []).forEach((i) => items.push({ type: 'image', data: i }));
  }
  if (contentFilter === 'all' || contentFilter === 'component_images') {
    (pendingComponentImages?.results || []).forEach((i) => items.push({ type: 'component_image', data: i as PendingComponentImage }));
  }
  if (contentFilter === 'all' || contentFilter === 'datasheets') {
    (pendingDatasheets?.results || []).forEach((d) => items.push({ type: 'datasheet', data: d }));
  }

  const loadedKeys = new Set(items.map(itemKey));
  restored
    .filter((i) => !loadedKeys.has(itemKey(i)) && (contentFilter === 'all' || contentFilter === countKeyOf[i.type]))
    .forEach((i) => items.push(i));

  const visible = items.filter((i) => !decided.has(itemKey(i)));

  // A decision refetches nothing until that type's loaded list runs low: refetching
  // every list after each approve used up the moderator's request limit.
  const markDecided = (key: string, approved: boolean) => {
    setActionError(null);
    const item = items.find((i) => itemKey(i) === key);
    if (!item) return;
    const type = item.type;
    setDecided((prev) => new Map(prev).set(key, { type, at: Date.now() }));
    setHistory((prev) => [{ item, approved, at: Date.now() }, ...prev.filter((d) => itemKey(d.item) !== key)].slice(0, HISTORY_MAX));
    const left = visible.filter((i) => i.type === type && itemKey(i) !== key).length;
    if (left < REFILL_AT) {
      queryClient.invalidateQueries({ queryKey: [pendingListKeys[type]] });
      queryClient.invalidateQueries({ queryKey: ['pendingCounts'] });
    }
  };

  const quickApprove = useMutation({
    mutationFn: (item: PendingItem) => decide(item, true),
    onSuccess: (_data, item) => markDecided(itemKey(item), true),
    onError: (err) => setActionError(parseApiError(err, 'Action failed. Please try again.')),
  });

  // an approval made in haste goes back to the queue, and opens in the viewer if it is open
  const undo = useMutation({
    mutationFn: (d: Decision) => undoApproval(d.item),
    onSuccess: (_data, d) => {
      const key = itemKey(d.item);
      setActionError(null);
      setHistory((prev) => prev.filter((x) => itemKey(x.item) !== key));
      setDecided((prev) => {
        const next = new Map(prev);
        next.delete(key);
        return next;
      });
      setRestored((prev) => [...prev.filter((i) => itemKey(i) !== key), { ...d.item, data: { ...d.item.data, is_approved: false } } as PendingItem]);
      queryClient.invalidateQueries({ queryKey: ['pendingCounts'] });
      setViewer((v) => (v ? { key, rejecting: false } : v));
    },
    onError: (err) => setActionError(parseApiError(err, 'Could not undo the approval.')),
  });
  const undoingKey = undo.isPending && undo.variables ? itemKey(undo.variables.item) : null;
  // Sort by date descending
  visible.sort((a, b) => new Date(itemDate(b)).getTime() - new Date(itemDate(a)).getTime());

  // pending totals (the lists hold the first 100 of each type)
  const countKeys = ['products', 'schematics', 'firmware', 'component_suggestions', 'recipes', 'images', 'component_images', 'datasheets'] as const;
  // the counts are refreshed now and then; take off what was decided since
  const decidedSinceCounts = [...decided.values()]
    .filter((d) => d.at > countsAt && (contentFilter === 'all' || contentFilter === countKeyOf[d.type])).length;
  const productsPending = productCategory
    ? counts?.product_categories?.find((c) => c.category === productCategory)?.count ?? 0
    : counts?.products || 0;
  const pendingTotal = counts
    ? countKeys.filter((k) => contentFilter === 'all' || contentFilter === k)
      .reduce((sum, k) => sum + (k === 'products' ? productsPending : counts[k] || 0), 0)
      - decidedSinceCounts
    : visible.length;

  const isLoading = loadingProducts || loadingSchematics || loadingFirmware || loadingComponentSuggestions || loadingRecipes || loadingImages || loadingComponentImages || loadingDatasheets;

  return (
    <>
      {/* Stat cards */}
      {counts && (
        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-4 mb-6">
          <StatCard label="PRODUCTS" value={counts.products} color="text-cyber-cyan" icon={Package} />
          <StatCard label="SCHEMATICS" value={counts.schematics} color="text-cyber-yellow" icon={FileText} />
          <StatCard label="FIRMWARE" value={counts.firmware} color="text-purple-400" icon={HardDrive} />
          <StatCard label="AI SUGGESTIONS" value={counts.component_suggestions} color="text-cyber-cyan" icon={Sparkles} />
          <StatCard label="RECIPES" value={counts.recipes} color="text-cyber-green" icon={Wrench} />
          <StatCard label="IMAGES" value={counts.images} color="text-cyber-pink" icon={ImageIcon} />
          <StatCard label="COMP IMAGES" value={counts.component_images} color="text-orange-400" icon={ImageIcon} />
          <StatCard label="DATASHEETS" value={counts.datasheets} color="text-purple-400" icon={BookOpen} />
        </div>
      )}

      {/* Sub-filter */}
      <div className="card-cyber p-4 mb-6">
        <div className="flex gap-2 flex-wrap">
          {(['all', 'products', 'schematics', 'firmware', 'component_suggestions', 'recipes', 'images', 'component_images', 'datasheets', 'product_requests'] as ContentFilter[]).map((f) => (
            <button
              key={f}
              onClick={() => setContentFilter(f)}
              className={clsx(
                'px-3 py-1.5 font-mono text-xs border transition-colors',
                contentFilter === f
                  ? 'border-cyber-yellow text-cyber-yellow bg-cyber-yellow/10'
                  : 'border-cyber-light/30 text-gray-500 hover:text-gray-300'
              )}
            >
              {f.toUpperCase()}
            </button>
          ))}
        </div>
      </div>

      {/* Products by category: the list above holds the first hundred products, photos first; a category reaches the rest */}
      {(contentFilter === 'all' || contentFilter === 'products') && counts?.product_categories && counts.product_categories.length > 1 && (
        <div className="card-cyber p-4 mb-6">
          <div className="font-mono text-xs text-gray-500 mb-2">
            PRODUCTS BY CATEGORY
            <span className="text-gray-600 ml-2 normal-case">the queue shows the first hundred products; pick a category to reach the rest</span>
          </div>
          <div className="flex gap-2 flex-wrap">
            {[{ category: '', count: counts.products }, ...counts.product_categories].map((c) => (
              <button
                key={c.category || 'all'}
                onClick={() => setProductCategory(c.category)}
                aria-pressed={productCategory === c.category}
                className={clsx(
                  'px-3 py-1.5 font-mono text-xs border transition-colors',
                  productCategory === c.category
                    ? 'border-cyber-cyan text-cyber-cyan bg-cyber-cyan/10'
                    : 'border-cyber-light/30 text-gray-500 hover:text-gray-300'
                )}
              >
                {(c.category ? categoryLabel(c.category) : 'All categories').toUpperCase()} ({c.count})
              </button>
            ))}
          </div>
        </div>
      )}

      {actionError && (
        <div className="card-cyber border-cyber-pink/50 text-cyber-pink px-4 py-3 mb-6 text-sm font-mono">
          {actionError}
        </div>
      )}

      {(contentFilter === 'all' || contentFilter === 'product_requests') && <ProductRequestsPanel />}

      {history.length > 0 && (
        <div className="card-cyber mb-4">
          <button onClick={() => setShowHistory((v) => !v)} aria-expanded={showHistory}
            className="w-full flex items-center gap-2 px-4 py-2 text-sm font-mono text-gray-400 hover:text-white">
            <History className="h-4 w-4" /> RECENT DECISIONS ({history.length})
            <span className="text-xs text-gray-600 normal-case">approved by mistake? undo it here</span>
            <ChevronDown className={clsx('h-4 w-4 ml-auto transition-transform', showHistory && 'rotate-180')} />
          </button>
          {showHistory && (
            <div className="px-4 pb-2 max-h-80 overflow-y-auto">
              <DecisionHistory history={history} onUndo={(d) => undo.mutate(d)} undoingKey={undoingKey} />
            </div>
          )}
        </div>
      )}

      {/* Results */}
      {isLoading ? (
        <div className="text-center py-12 text-gray-500">Loading pending content...</div>
      ) : visible.length > 0 ? (
        <>
          <div className="flex items-center justify-between mb-4">
            <div className="text-sm text-gray-500 font-mono">
              {pendingTotal > visible.length ? `${visible.length} of ${pendingTotal} pending items shown` : `${visible.length} pending items`}
            </div>
            <button
              onClick={() => setViewer({ key: itemKey(visible[0]), rejecting: false })}
              className="btn-cyber text-sm inline-flex items-center gap-1"
            >
              <Eye className="h-4 w-4" /> REVIEW ONE BY ONE
            </button>
          </div>

          <div className="overflow-x-auto card-cyber">
            <table className="w-full">
              <thead>
                <tr className="border-b border-cyber-light/30">
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_type')}</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500">TITLE</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500 hidden md:table-cell">SUBMITTED BY</th>
                  <th className="text-left px-4 py-3 font-mono text-xs text-gray-500 hidden lg:table-cell">{t('moderation.col_date')}</th>
                  <th className="text-right px-4 py-3 font-mono text-xs text-gray-500">{t('moderation.col_actions')}</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((item) => {
                  const TypeIcon = typeIcons[item.type];
                  const key = itemKey(item);
                  const thumb = itemThumbnail(item);
                  return (
                    <tr key={key} className="border-b border-cyber-light/10 hover:bg-cyber-light/5 transition-colors">
                      <td className="px-4 py-3">
                        <span className={clsx(
                          'px-2 py-0.5 text-xs font-mono border inline-flex items-center gap-1',
                          typeBadgeColors[item.type]
                        )}>
                          <TypeIcon className="h-3 w-3" />
                          {item.type.toUpperCase()}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-sm">
                        <button
                          onClick={() => setViewer({ key, rejecting: false })}
                          className="flex items-center gap-3 text-left text-white hover:text-cyber-cyan transition-colors"
                        >
                          {thumb && (
                            <img src={thumb} alt="" loading="lazy" className="h-10 w-10 flex-shrink-0 object-contain bg-black/40 border border-cyber-light/20" />
                          )}
                          <span>{itemTitle(item)}</span>
                        </button>
                      </td>
                      <td className="px-4 py-3 text-sm text-gray-400 hidden md:table-cell">{itemUser(item) || 'imported'}</td>
                      <td className="px-4 py-3 text-sm text-gray-500 font-mono hidden lg:table-cell">{formatDate(itemDate(item))}</td>
                      <td className="px-4 py-3 text-right">
                        <div className="flex items-center gap-3 justify-end">
                          <button
                            onClick={() => setViewer({ key, rejecting: false })}
                            className="text-cyber-cyan hover:text-white text-sm font-mono flex items-center gap-1 transition-colors"
                          >
                            <Eye className="h-4 w-4" />
                            {t('moderation.btn_view')}
                          </button>
                          <button
                            onClick={() => quickApprove.mutate(item)}
                            disabled={quickApprove.isPending}
                            className="text-cyber-green hover:text-white text-sm font-mono flex items-center gap-1 transition-colors disabled:opacity-50"
                          >
                            <Check className="h-4 w-4" />
                            APPROVE
                          </button>
                          <button
                            onClick={() => setViewer({ key, rejecting: true })}
                            className="text-cyber-pink hover:text-white text-sm font-mono flex items-center gap-1 transition-colors"
                          >
                            <X className="h-4 w-4" />
                            REJECT
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <div className="text-center py-20">
          <CheckCircle className="h-16 w-16 text-cyber-green/30 mx-auto mb-4" />
          <h3 className="font-display text-xl text-white mb-2">{t('moderation.no_reports')}</h3>
          <p className="text-gray-500">No pending content to review.</p>
        </div>
      )}

      {viewer && (
        <ReviewViewer
          key={viewer.rejecting ? `reject-${viewer.key}` : 'view'}
          items={visible}
          activeKey={viewer.key}
          total={Math.max(pendingTotal, visible.length)}
          startRejecting={viewer.rejecting}
          onNavigate={(key) => setViewer({ key, rejecting: false })}
          onClose={closeViewer}
          onDecided={markDecided}
          history={history}
          onUndo={(d) => undo.mutate(d)}
          undoingKey={undoingKey}
          undoError={undo.isError ? actionError : null}
        />
      )}
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Stat Card                                                          */
/* ------------------------------------------------------------------ */

function StatCard({ label, value, color, icon: Icon }: {
  label: string;
  value: number;
  color: string;
  icon: React.ComponentType<{ className?: string }>;
}) {
  return (
    <div className="card-cyber p-4 flex items-center gap-3">
      <Icon className={clsx('h-5 w-5', color)} />
      <div>
        <p className={clsx('text-2xl font-display font-bold', color)}>{value}</p>
        <p className="text-xs font-mono text-gray-500">{label}</p>
      </div>
    </div>
  );
}
