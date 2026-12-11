"use client";

import React, { useState, useEffect } from 'react';
import { useSearchParams } from 'next/navigation';
import {
  Box,
  Container,
  Paper,
  Typography,
  Grid,
  Divider,
  Avatar,
  TextField,
  Button,
  List,
  ListItem,
  ListItemText,
  ListItemAvatar,
  Card,
  CardContent,
  CircularProgress,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Link,
  IconButton,
  Chip,
  Stack,
  Tooltip,
} from '@mui/material';
import {
  Comment as CommentIcon,
  Send as SendIcon,
  Link as LinkIcon,
  CalendarToday,
  Person,
  PersonOutline,
  Description,
  Image,
  ThumbUpOutlined,
  VisibilityOutlined,
  Close,
  InfoOutlined,
  MoreVert as MoreVertIcon,
  OpenInNew as OpenInNewIcon,
  Add as AddIcon,
  History as HistoryIcon,
  Edit as EditIcon,
  ContentCopy as ContentCopyIcon,
} from '@mui/icons-material';
import EmailIcon from '@mui/icons-material/Email';
import FacebookIcon from '@mui/icons-material/Facebook';
import TwitterIcon from '@mui/icons-material/Twitter';
import WhatsAppIcon from '@mui/icons-material/WhatsApp';
import LinkedInIcon from '@mui/icons-material/LinkedIn';
import CopyrightIcon from '@mui/icons-material/Copyright';
import VerifiedUserIcon from '@mui/icons-material/VerifiedUser';
import Popover from '@mui/material/Popover';
import axios from 'axios';
import { Close as CloseIcon } from '@mui/icons-material';
import { useTheme } from '@mui/material/styles';
import { formatDocIdForDisplay, formatDocIdForUrl } from '@/utils/docidUtils';
import { useSelector } from 'react-redux';
import { useTranslation } from 'react-i18next';

import LocalContextsLabels from '@/components/LocalContexts/LocalContextsLabels';
import MaskedNationalIdField from '@/components/MaskedNationalIdField';
import { sanitizeRichText } from '@/lib/sanitizeRichText';
import { useToast } from '@/context/ToastContext';

const IDENTIFIER_TYPE_LABELS = {
  ror: 'ROR',
  isni: 'ISNI',
  ringgold: 'Ringgold',
  grid: 'GRID',
  viaf: 'VIAF',
};

const isNationalIdCreator = (item) => {
  const type = String(item?.identifier_type || '').trim().toLowerCase();
  if (type === 'national_id') return true;
  if (type === 'orcid') return false;
  const identifier = String(item?.identifier || '');
  if (!identifier) return false;
  if (/orcid\.org/i.test(identifier)) return false;
  if (/^https?:\/\//i.test(identifier)) return false;
  if (/^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$/i.test(identifier.trim())) return false;
  return true;
};

const CREATOR_IDENTIFIER_LABEL_KEYS = {
  orcid: 'docid_page.modal.creator_fields.identifier_labels.orcid',
  national_id: 'docid_page.modal.creator_fields.identifier_labels.national_id',
  isni: 'docid_page.modal.creator_fields.identifier_labels.isni',
  viaf: 'docid_page.modal.creator_fields.identifier_labels.viaf',
  researcher: 'docid_page.modal.creator_fields.identifier_labels.researcher',
  scopus: 'docid_page.modal.creator_fields.identifier_labels.scopus',
  openalex: 'docid_page.modal.creator_fields.identifier_labels.openalex',
};

const resolveCreatorIdentifierKind = (item) => {
  const type = String(item?.identifier_type || '').trim().toLowerCase();
  if (CREATOR_IDENTIFIER_LABEL_KEYS[type]) return type;

  const identifier = String(item?.identifier || '');
  if (/orcid\.org/i.test(identifier) || /^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$/i.test(identifier.trim())) {
    return 'orcid';
  }
  if (/isni\.org/i.test(identifier)) return 'isni';
  if (/viaf\.org/i.test(identifier)) return 'viaf';
  if (/openalex\.org/i.test(identifier)) return 'openalex';
  if (/scopus\.com/i.test(identifier)) return 'scopus';
  if (isNationalIdCreator(item)) return 'national_id';
  return type;
};

const getCreatorIdentifierLabel = (item, translate) => {
  const kind = resolveCreatorIdentifierKind(item);
  if (CREATOR_IDENTIFIER_LABEL_KEYS[kind]) {
    return translate(CREATOR_IDENTIFIER_LABEL_KEYS[kind]);
  }
  if (kind) {
    const prettyType = kind.replace(/[_-]+/g, ' ').replace(/\b\w/g, (char) => char.toUpperCase());
    return translate('docid_page.modal.creator_fields.identifier_labels.typed', { type: prettyType });
  }
  return translate('docid_page.modal.identifier_field');
};

const getCreatorDisplayName = (item) => {
  const fromParts = [item?.given_name, item?.family_name].filter(Boolean).join(' ').trim();
  return fromParts || item?.creator_name || item?.family_name || '';
};

// Related DOCiDs: resource_types names as stored (lowercased) -> label keys
// under docid_page.sections.related_types. The database spells type 1
// "Indigeneous Knowledge"; the label fixes it. Unknown names show as stored.
const RELATED_TYPE_KEYS = {
  'indigeneous knowledge': 'indigenous_knowledge',
  'indigenous knowledge': 'indigenous_knowledge',
  'patent': 'patent',
  'cultural heritage': 'cultural_heritage',
  'project': 'project',
  'funder': 'funder',
  'dmp (data management plan)': 'dmp',
  'manuscripts': 'manuscripts',
  'masters thesis': 'masters_thesis',
  'phd thesis': 'phd_thesis',
};

// Long owner or author names wrap inside the chip instead of being cut off.
const RELATED_CHIP_SX = {
  maxWidth: '100%',
  height: 'auto',
  '& .MuiChip-label': { whiteSpace: 'normal', py: 0.5 },
};

// Show a publication_date at the precision it was given:
// "2019" -> "2019", "2019-05" -> "May 2019", "2019-05-14" -> "14 May 2019".
const formatPublicationDate = (value) => {
  if (!value) return '';
  const m = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?/.exec(String(value));
  if (!m) return String(value);
  const [, y, mo, d] = m;
  if (!mo) return y;
  const date = new Date(Number(y), Number(mo) - 1, d ? Number(d) : 1);
  return date.toLocaleDateString('en-GB', d
    ? { day: 'numeric', month: 'long', year: 'numeric' }
    : { month: 'long', year: 'numeric' });
};

const DocIDPage =({ initialPublication = null, docId: propDocId = null }) => {
  const searchParams = useSearchParams();
  const lcDemoProjectId = searchParams?.get('lc_demo') || null;
  const [comment, setComment] = useState('');
  const [docData, setDocData] = useState(initialPublication);
  const [loading, setLoading] = useState(!initialPublication);
  const [error, setError] = useState(null);
  const [anchorEl, setAnchorEl] = useState(null);
  const [selectedSection, setSelectedSection] = useState(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [revealedNationalIds, setRevealedNationalIds] = useState({});
  const [creatorRoles, setCreatorRoles] = useState([]);
  // Maps publication_type_id -> publication_type_name for the Publication(s) modal.
  const [publicationTypeNames, setPublicationTypeNames] = useState({});

  useEffect(() => {
    let cancelled = false;
    axios.get('/api/publications/get-list-publication-types')
      .then((res) => {
        if (cancelled || !Array.isArray(res.data)) return;
        const map = {};
        res.data.forEach((row) => { map[row.id] = row.publication_type_name; });
        setPublicationTypeNames(map);
      })
      .catch((err) => console.error('Error fetching publication types:', err));
    return () => { cancelled = true; };
  }, []);
  const [featureModal, setFeatureModal] = useState(false);
  const [comments, setComments] = useState([]);
  const [commentLoading, setCommentLoading] = useState(false);
  const [commentsLoading, setCommentsLoading] = useState(false);
  const [showAllComments, setShowAllComments] = useState(false);
  const [replyingTo, setReplyingTo] = useState(null);
  const [replyText, setReplyText] = useState('');
  const [expandedReplies, setExpandedReplies] = useState(new Set());
  const [commentsModalOpen, setCommentsModalOpen] = useState(false);
  const [publicationId, setPublicationId] = useState(initialPublication?.id || null);
  const [commentError, setCommentError] = useState('');
  const [commentSuccess, setCommentSuccess] = useState('');
  const [stats, setStats] = useState({ views: 0, downloads: 0, comments: 0 });
  const [filesStats, setFilesStats] = useState({ files: [], documents: [] });
  const { showToast } = useToast();

  // Related DOCiDs (URAAS keyword overlap, via /api/publications/<id>/related-docids)
  const [relatedDocids, setRelatedDocids] = useState([]);
  const [relatedDocidsStatus, setRelatedDocidsStatus] = useState('loading'); // loading | loaded | unavailable

  // Version history state
  const [versionHistory, setVersionHistory] = useState(null);

  // Checksum / integrity verification state.
  // checksumByKey maps `${objectClass}:${id}` -> the object's stored checksum info.
  const [checksumByKey, setChecksumByKey] = useState(null);
  const [checksumLoading, setChecksumLoading] = useState(false);
  const [checksumError, setChecksumError] = useState('');
  const [expandedChecksumKeys, setExpandedChecksumKeys] = useState(new Set());
  // Client-side "verify a downloaded file" results, keyed by `${objectClass}:${id}`.
  // Each value: { status: 'hashing'|'match'|'mismatch'|'error', computed, fileName }.
  const [localVerifyByKey, setLocalVerifyByKey] = useState({});

  // Redux state
  const { user, isAuthenticated } = useSelector((state) => state.auth);
  
  // Server component provides docId as a prop. Fallback to current URL path
  // segments if for some reason it wasn't passed (defensive).
  const docId = propDocId
    || (typeof window !== 'undefined'
      ? decodeURIComponent(window.location.pathname.replace(/^\/docid\//, ''))
      : '');
  
  const theme = useTheme();
  const { t } = useTranslation();

  // Fetch comments for this DOCiD
  const fetchComments = async () => {
    if (!publicationId) return;

    try {
      setCommentsLoading(true);
      const response = await axios.get(`/api/publications/${publicationId}/comments`);

      // Handle the improved API response structure
      if (response.data.comments) {
        setComments(response.data.comments);
      } else if (Array.isArray(response.data)) {
        setComments(response.data);
      } else {
        setComments([]);
      }

      // Log any service messages for debugging
      if (response.data.message) {
        console.log('Comments service message:', response.data.message);
      }
    } catch (error) {
      console.error('Error fetching comments:', error);

      // Check if it's a service unavailable error vs other errors
      if (error.response?.status === 503) {
        console.log('Comments service is temporarily unavailable');
      } else {
        console.log('Comments could not be loaded');
      }

      setComments([]);
    } finally {
      setCommentsLoading(false);
    }
  };

  useEffect(() => {
    // Skip the client-side fetch when the Server Component already supplied
    // the publication payload — keeps Scholar/SEO crawl identical to user view
    // and avoids a redundant network round-trip on first paint.
    if (initialPublication) {
      // Still need to fetch version history in the background.
      (async () => {
        try {
          const versionsResponse = await axios.get(`/api/publications/versions/${initialPublication.id}`);
          if (versionsResponse.data && versionsResponse.data.total_versions > 1) {
            setVersionHistory(versionsResponse.data);
          }
        } catch (versionError) {
          console.error('Error fetching version history:', versionError);
        }
      })();
      return;
    }
    const fetchDocData = async () => {
      try {
        setLoading(true);
        // Decode the docId from URL (it comes already encoded), then re-encode for query parameter
        const decodedDocId = decodeURIComponent(docId);
        console.log('Fetching DOCiD:', decodedDocId);

        // Fetch publication directly by DOCiD using query parameter
        try {
          const response = await axios.get(`/api/publications/docid?docid=${encodeURIComponent(decodedDocId)}`);
          console.log('DocData received:', response.data);
          console.log('Published field:', response.data.published);
          console.log('Published_isoformat field:', response.data.published_isoformat);
          setPublicationId(response.data.id);
          setDocData(response.data);

          // Fetch version history
          try {
            const versionsResponse = await axios.get(`/api/publications/versions/${response.data.id}`);
            if (versionsResponse.data && versionsResponse.data.total_versions > 1) {
              setVersionHistory(versionsResponse.data);
            }
          } catch (versionError) {
            console.error('Error fetching version history:', versionError);
          }
        } catch (apiError) {
          // Handle API errors
          if (apiError.response?.status === 404) {
            throw new Error('DOCiD not found');
          } else if (apiError.response?.status === 502) {
            throw new Error('External API issue - please try again later');
          } else {
            throw apiError;
          }
        }
      } catch (err) {
        console.error('Error in fetchDocData:', err);
        setError(err.response?.data?.message || err.message || 'Failed to load DOCiD data');
      } finally {
        setLoading(false);
      }
    };

    fetchDocData();
  }, [docId]);

  // Fetch comments when publication ID is available
  useEffect(() => {
    if (publicationId) {
      fetchComments();
    }
  }, [publicationId]);

  // Fetch related DOCiDs when publication ID is available
  useEffect(() => {
    if (!publicationId) return;
    let cancelled = false;
    setRelatedDocidsStatus('loading');
    axios.get(`/api/publications/${publicationId}/related-docids`)
      .then((response) => {
        if (cancelled) return;
        setRelatedDocids(Array.isArray(response.data?.related) ? response.data.related : []);
        setRelatedDocidsStatus('loaded');
      })
      .catch(() => {
        if (cancelled) return;
        setRelatedDocids([]);
        setRelatedDocidsStatus('unavailable');
      });
    return () => { cancelled = true; };
  }, [publicationId]);

  // Track view and fetch stats when publication ID is available
  useEffect(() => {
    const trackViewAndFetchStats = async () => {
      if (!publicationId) return;

      try {
        // Track view
        await axios.post(`/api/publications/${publicationId}/views`, {
          user_id: user?.user_id || null,
        });

        // Fetch stats
        const statsResponse = await axios.get(`/api/publications/${publicationId}/stats`);
        if (statsResponse.data.status === 'success') {
          setStats(statsResponse.data.stats);
        }

        // Fetch individual files/documents stats
        const filesStatsResponse = await axios.get(`/api/publications/${publicationId}/files-stats`);
        if (filesStatsResponse.data.status === 'success') {
          setFilesStats({
            files: filesStatsResponse.data.files || [],
            documents: filesStatsResponse.data.documents || []
          });
        }
      } catch (error) {
        console.error('Error with analytics:', error);
      }
    };

    trackViewAndFetchStats();
  }, [publicationId, user]);

  // Fetch creator roles
  useEffect(() => {
    const fetchCreatorRoles = async () => {
      try {
        const response = await axios.get('/api/publications/get-list-creators-roles');
        console.log('Fetched creator roles:', response.data);
        setCreatorRoles(response.data);
      } catch (error) {
        console.error('Error fetching creator roles:', error);
      }
    };
    fetchCreatorRoles();
  }, []);

  if (loading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '100vh' }}>
        <CircularProgress />
      </Box>
    );
  }

  if (error) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '100vh' }}>
        <Typography color="error">{error}</Typography>
      </Box>
    );
  }

  if (!docData) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '100vh' }}>
        <Typography>{t('docid_page.docid_not_found')}</Typography>
      </Box>
    );
  }

  // Section counts using actual data
  const sectionData = [
    { 
      type: 'publications',
      label: t('docid_page.sections.publications'), 
      count: docData.publications_files?.length || 0,
      data: docData.publications_files || []
    },
    { 
      type: 'documents',
      label: t('docid_page.sections.documents'), 
      count: docData.publication_documents?.length || 0,
      data: docData.publication_documents || []
    },
    { 
      type: 'creators',
      label: t('docid_page.sections.creators'), 
      count: docData.publication_creators?.length || 0,
      data: docData.publication_creators || []
    },
    {
      type: 'organizations',
      label: t('docid_page.sections.organizations'),
      count: (docData.publication_organizations?.length || 0) + (docData.research_resources?.length || 0),
      data: docData.publication_organizations || []
    },
    {
      type: 'funders',
      label: t('docid_page.sections.funders'), 
      count: docData.publication_funders?.length || 0,
      data: docData.publication_funders || []
    },
    { 
      type: 'projects',
      label: t('docid_page.sections.projects'), 
      count: docData.publication_projects?.length || 0,
      data: docData.publication_projects || []
    }
  ];

  const getOpenAccessColor = (status) => {
    const colorMap = {
      gold: '#F2A900',
      green: '#4CAF50',
      hybrid: '#FF9800',
      bronze: '#CD7F32',
      closed: '#9E9E9E',
    };
    return colorMap[status] || '#9E9E9E';
  };

  const getOpenAccessLabel = (status) => {
    const labelMap = {
      gold: 'Gold Open Access',
      green: 'Green Open Access',
      hybrid: 'Hybrid Open Access',
      bronze: 'Bronze Open Access',
      closed: 'Closed Access',
    };
    return labelMap[status] || status;
  };

  const identifiers = [
    {
      label: 'APA Handle iD',
      value: 1
    },
    {
      label: 'Datacite',
      value: 2
    },
    {
      label: 'CrossRef',
      value: 3
    },
    {
      label: 'DOI',
      value: 4,
      disabled: true
    }
  ];

  const getIdentifierLabel = (identifierId) => {
    const identifier = identifiers.find(id => id.value === parseInt(identifierId));
    return identifier ? identifier.label : 'Unknown';
  };

  const getRoleName = (roleId) => {
    console.log('Role ID:', roleId);
    console.log('Creator roles:', creatorRoles);
    if (!roleId || !creatorRoles || !Array.isArray(creatorRoles) || creatorRoles.length === 0) return 'Loading...';
    
    const role = creatorRoles.find(role => {
      if (!role || !role.role_id) return false;
      return role.role_id.toString() === roleId.toString();
    });
    console.log('Role:', role);
    
    return role ? role.role_name : 'Unknown Role';
  };

  const handleCommentSubmit = async (e) => {
    e.preventDefault();
    
    if (!comment.trim() || !publicationId) {
      return;
    }

    // Clear previous messages
    setCommentError('');
    setCommentSuccess('');

    try {
      setCommentLoading(true);
      
      console.log('User ID:', user?.id);
      console.log('User object:', user);
      console.log('Publication ID:', publicationId);
      
      const commentObject = {
        comment_text: comment.trim(),
        comment_type: "general",
        parent_comment_id: null,
        user_id: user?.id || 0
      };
      
      console.log('Comment object being submitted:', commentObject);
      
      const response = await axios.post(
        `/api/publications/${publicationId}/comments`,
        commentObject
      );

      console.log('Comment submission response:', response);

      if (response.status === 201 || response.status === 200) {
        // Clear the comment input
        setComment('');
        // Refresh comments
        await fetchComments();
        // Show success message
        setCommentSuccess(t('docid_page.comments.success.comment_posted'));
        // Clear success message after 3 seconds
        setTimeout(() => setCommentSuccess(''), 3000);
      }
    } catch (error) {
      console.error('Error submitting comment:', error);
      console.error('Error response:', error.response);
      
      // Show user-friendly error messages based on the error type
      let errorMessage = t('docid_page.comments.errors.generic');
      
      if (error.response?.status === 503) {
        errorMessage = t('docid_page.comments.errors.service_unavailable');
      } else if (error.response?.status === 401) {
        errorMessage = t('docid_page.comments.errors.login_required');
      } else if (error.response?.status === 403) {
        errorMessage = t('docid_page.comments.errors.no_permission');
      } else if (error.response?.status === 400) {
        errorMessage = t('docid_page.comments.errors.invalid_comment');
      } else if (error.response?.status === 429) {
        errorMessage = t('docid_page.comments.errors.too_many_requests');
      } else if (error.response?.data?.error) {
        errorMessage = error.response.data.error;
      } else if (error.code === 'NETWORK_ERROR' || error.message.includes('Network Error')) {
        errorMessage = t('docid_page.comments.errors.network_error');
      } else if (error.code === 'ECONNABORTED' || error.message.includes('timeout')) {
        errorMessage = t('docid_page.comments.errors.timeout');
      }
      
      // Show error message to user
      setCommentError(errorMessage);
      // Clear error message after 5 seconds
      setTimeout(() => setCommentError(''), 5000);
      
      console.log('User-friendly error:', errorMessage);
    } finally {
      setCommentLoading(false);
    }
  };

  const handleReplySubmit = async (parentId) => {
    if (!replyText.trim() || !publicationId) {
      return;
    }

    // Clear previous messages
    setCommentError('');
    setCommentSuccess('');

    try {
      setCommentLoading(true);
      
      console.log('Reply - User ID:', user?.id);
      console.log('Reply - Publication ID:', publicationId);
      console.log('Reply - Parent ID:', parentId);
      
      const replyObject = {
        comment_text: replyText.trim(),
        comment_type: "general",
        parent_comment_id: parseInt(parentId, 10),
        user_id: user?.id || 0
      };
      
      console.log('Reply object being submitted:', replyObject);
      
      const response = await axios.post(
        `/api/publications/${publicationId}/comments`,
        replyObject
      );

      console.log('Reply submission response:', response);

      if (response.status === 201 || response.status === 200) {
        // Clear the reply input
        setReplyText('');
        setReplyingTo(null);
        // Refresh comments
        await fetchComments();
        // Show success message
        setCommentSuccess(t('docid_page.comments.success.reply_posted'));
        // Clear success message after 3 seconds
        setTimeout(() => setCommentSuccess(''), 3000);
      }
    } catch (error) {
      console.error('Error submitting reply:', error);
      console.error('Reply error response:', error.response);
      
      // Show user-friendly error messages based on the error type
      let errorMessage = t('docid_page.comments.errors.reply_generic');
      
      if (error.response?.status === 503) {
        errorMessage = t('docid_page.comments.errors.service_unavailable');
      } else if (error.response?.status === 401) {
        errorMessage = t('docid_page.comments.errors.login_required');
      } else if (error.response?.status === 403) {
        errorMessage = t('docid_page.comments.errors.no_permission');
      } else if (error.response?.status === 400) {
        errorMessage = t('docid_page.comments.errors.invalid_comment');
      } else if (error.response?.status === 429) {
        errorMessage = t('docid_page.comments.errors.too_many_requests');
      } else if (error.response?.data?.error) {
        errorMessage = error.response.data.error;
      } else if (error.code === 'NETWORK_ERROR' || error.message.includes('Network Error')) {
        errorMessage = t('docid_page.comments.errors.network_error');
      } else if (error.code === 'ECONNABORTED' || error.message.includes('timeout')) {
        errorMessage = t('docid_page.comments.errors.timeout');
      }
      
      // Show error message to user
      setCommentError(errorMessage);
      // Clear error message after 5 seconds
      setTimeout(() => setCommentError(''), 5000);
      
      console.log('User-friendly reply error:', errorMessage);
    } finally {
      setCommentLoading(false);
    }
  };

  const handleReplyClick = (commentId) => {
    setReplyingTo(commentId);
    setReplyText('');
  };

  const handleCancelReply = () => {
    setReplyingTo(null);
    setReplyText('');
  };

  const toggleRepliesExpansion = (commentId) => {
    const newExpanded = new Set(expandedReplies);
    if (newExpanded.has(commentId)) {
      newExpanded.delete(commentId);
    } else {
      newExpanded.add(commentId);
    }
    setExpandedReplies(newExpanded);
  };

  const handleCommentsModalOpen = () => {
    setCommentsModalOpen(true);
  };

  const handleCommentsModalClose = () => {
    setCommentsModalOpen(false);
    setReplyingTo(null);
    setReplyText('');
  };

 

  // Format date for published date (more user-friendly)
  const formatDate = (dateString) => {
    if (!dateString) return t('docid_page.date_not_available');
    
    // Handle different date formats
    let date;
    
    // If it's a number (timestamp), convert it
    if (typeof dateString === 'number') {
      // Check if it's in seconds (Unix timestamp) or milliseconds
      if (dateString < 10000000000) {
        // It's in seconds, convert to milliseconds
        date = new Date(dateString * 1000);
      } else {
        // It's already in milliseconds
        date = new Date(dateString);
      }
    } else {
      // It's a string, parse it directly
      date = new Date(dateString);
    }
    
    // Check if the date is valid
    if (isNaN(date.getTime())) {
      console.error('Invalid date:', dateString);
      return t('docid_page.invalid_date');
    }
    
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

    const day = days[date.getUTCDay()];
    const month = months[date.getUTCMonth()];
    const dateNum = date.getUTCDate();
    const year = date.getUTCFullYear();

    return `${day}, ${month} ${dateNum}, ${year}`;
  };

  // Format date for comments (with time)
  const formatCommentDate = (dateString) => {
    const date = new Date(dateString);
    return date.toLocaleDateString() + ' ' + date.toLocaleTimeString();
  };

  // Calculate total comment count including replies
  const getTotalCommentCount = () => {
    let total = comments.length;
    comments.forEach(comment => {
      if (comment.replies) {
        total += comment.replies.length;
      }
    });
    return total;
  };

  const handleShareClick = (event) => {
    setAnchorEl(event.currentTarget);
  };

  const handleShareClose = () => {
    setAnchorEl(null);
  };

  const open = Boolean(anchorEl);

  // Share handlers
  const handleEmailShare = () => {
    const subject = encodeURIComponent(`Check out this DOCiD: ${docData.document_title}`);
    const body = encodeURIComponent(
      `Check out this DOCiD:\n\n` +
      `Title: ${docData.document_title}\n` +
      `Description: ${docData.document_description.replace(/<[^>]+>/g, '')}\n\n` +
      `Link: ${window.location.href}`
    );
    window.open(`mailto:?subject=${subject}&body=${body}`);
    handleShareClose();
  };

  const handleFacebookShare = () => {
    const url = encodeURIComponent(window.location.href);
    window.open(`https://www.facebook.com/sharer/sharer.php?u=${url}`, '_blank');
    handleShareClose();
  };

  const handleTwitterShare = () => {
    const text = encodeURIComponent(`Check out this DOCiD: ${docData.document_title}`);
    const url = encodeURIComponent(window.location.href);
    window.open(`https://twitter.com/intent/tweet?text=${text}&url=${url}`, '_blank');
    handleShareClose();
  };

  const handleWhatsAppShare = () => {
    const text = encodeURIComponent(`Check out this DOCiD: ${docData.document_title}\n${window.location.href}`);
    window.open(`https://wa.me/?text=${text}`, '_blank');
    handleShareClose();
  };

  const handleLinkedInShare = () => {
    const url = encodeURIComponent(window.location.href);
    const title = encodeURIComponent(docData.document_title);
    window.open(`https://www.linkedin.com/sharing/share-offsite/?url=${url}&title=${title}`, '_blank');
    handleShareClose();
  };

  const handleCopyLink = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href);
      showToast('Link copied to clipboard!', 'success', { autoHideDuration: 3000 });
      handleShareClose();
    } catch (error) {
      console.error('Failed to copy link:', error);
      showToast('Failed to copy link', 'error', { autoHideDuration: 3000 });
    }
  };

  const handleViewSection = (section) => {
    setSelectedSection(section);
    setRevealedNationalIds({});
    setModalOpen(true);
  };

  const handleCloseModal = () => {
    setModalOpen(false);
    setSelectedSection(null);
    setRevealedNationalIds({});
  };

  // Helper function to get download count for a specific file or document
  const getDownloadCount = (itemId, isDocument) => {
    if (isDocument) {
      const doc = filesStats.documents.find(d => d.id === itemId);
      return doc ? doc.downloads : 0;
    } else {
      const file = filesStats.files.find(f => f.id === itemId);
      return file ? file.downloads : 0;
    }
  };

  // Human-readable byte size for checksum display.
  const formatByteSize = (bytes) => {
    if (bytes === null || bytes === undefined) return '';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let size = Number(bytes);
    let unitIndex = 0;
    while (size >= 1024 && unitIndex < units.length - 1) {
      size /= 1024;
      unitIndex += 1;
    }
    return `${unitIndex === 0 ? size : size.toFixed(1)} ${units[unitIndex]}`;
  };

  // Toggle the per-file checksum panel. Fetches all checksums for this DOCiD
  // once (via AJAX), then reveals the requested object's stored fingerprint.
  const handleToggleChecksum = async (item, objectClass) => {
    const key = `${objectClass}:${item.id}`;

    setExpandedChecksumKeys((previous) => {
      const next = new Set(previous);
      if (next.has(key)) {
        next.delete(key);
      } else {
        next.add(key);
      }
      return next;
    });

    // Already loaded — nothing more to fetch.
    if (checksumByKey) return;

    try {
      setChecksumLoading(true);
      setChecksumError('');
      const identifier = docData.document_docid || docData.docid || docId;
      const response = await axios.get('/api/verify', { params: { identifier } });
      const objects = response.data?.objects || [];
      const nextMap = {};
      objects.forEach((object) => {
        nextMap[`${object.object_class}:${object.id}`] = object;
      });
      setChecksumByKey(nextMap);
    } catch (error) {
      console.error('Checksum verification failed:', error);
      setChecksumError('Could not load checksum information. Please try again.');
    } finally {
      setChecksumLoading(false);
    }
  };

  // Client-side integrity check: hash the visitor's own copy of the file in the
  // browser (Web Crypto, no upload) and compare to the stored checksum.
  const handleVerifyLocalFile = async (checksumKey, storedChecksum, event) => {
    const selectedFile = event.target.files && event.target.files[0];
    // Allow re-selecting the same file later.
    event.target.value = '';
    if (!selectedFile) return;

    setLocalVerifyByKey((previous) => ({
      ...previous,
      [checksumKey]: { status: 'hashing', fileName: selectedFile.name },
    }));

    try {
      const fileBuffer = await selectedFile.arrayBuffer();
      const digestBuffer = await window.crypto.subtle.digest('SHA-256', fileBuffer);
      const computedChecksum = Array.from(new Uint8Array(digestBuffer))
        .map((byte) => byte.toString(16).padStart(2, '0'))
        .join('');
      const isMatch = computedChecksum.toLowerCase() === (storedChecksum || '').toLowerCase();
      setLocalVerifyByKey((previous) => ({
        ...previous,
        [checksumKey]: {
          status: isMatch ? 'match' : 'mismatch',
          computed: computedChecksum,
          fileName: selectedFile.name,
        },
      }));
    } catch (error) {
      console.error('Client-side hashing failed:', error);
      setLocalVerifyByKey((previous) => ({
        ...previous,
        [checksumKey]: { status: 'error', fileName: selectedFile.name },
      }));
    }
  };

  const handleDownloadFile = async (fileUrlOrItem, itemType = null) => {
    // Handle both old call style (just URL) and new style (item object)
    let fileUrl, fileId, isDocument;

    console.log('handleDownloadFile called with:', fileUrlOrItem, 'itemType:', itemType);

    if (typeof fileUrlOrItem === 'string') {
      // Old style: just URL passed
      fileUrl = fileUrlOrItem;
      fileId = null;
      isDocument = false;
    } else {
      // New style: item object passed
      fileUrl = fileUrlOrItem.file_url;
      fileId = fileUrlOrItem.id;
      isDocument = itemType === 'document';
    }

    console.log('Extracted:', { fileUrl, fileId, isDocument });

    if (!fileUrl) {
      console.error('No file URL provided');
      showToast(t('docid_page.file_errors.no_url'), 'error');
      return;
    }

    // Track download if we have an ID
    if (fileId) {
      console.log('Tracking download for fileId:', fileId);
      try {
        const endpoint = isDocument
          ? `/api/publications/documents/${fileId}/downloads`
          : `/api/publications/files/${fileId}/downloads`;

        await axios.post(endpoint, {
          user_id: user?.user_id || null,
        });

        // Refresh stats after tracking download
        const statsResponse = await axios.get(`/api/publications/${publicationId}/stats`);
        if (statsResponse.data.status === 'success') {
          setStats(statsResponse.data.stats);
        }

        // Refresh individual files/documents stats
        const filesStatsResponse = await axios.get(`/api/publications/${publicationId}/files-stats`);
        if (filesStatsResponse.data.status === 'success') {
          setFilesStats({
            files: filesStatsResponse.data.files || [],
            documents: filesStatsResponse.data.documents || []
          });
        }
      } catch (error) {
        console.error('Error tracking download:', error);
        // Continue with download even if tracking fails
      }
    } else {
      console.warn('No fileId found, download will not be tracked. Item:', fileUrlOrItem);
    }

    let fullUrl;

    // Check if fileUrl is already a complete URL
    if (fileUrl.startsWith('http://') || fileUrl.startsWith('https://')) {
      fullUrl = fileUrl;
    } else if (!fileUrl.startsWith('/') && fileUrl.includes('.')) {
      // Looks like an external URL pasted without protocol (e.g. "youtube.com/...")
      fullUrl = 'https://' + fileUrl;
    } else {
      // Local file path — construct with base URL
      const baseUrl = process.env.NEXT_PUBLIC_UPLOAD_BASE_URL || process.env.NEXT_PUBLIC_API_BASE_URL || '';
      if (!baseUrl) {
        console.error('No base URL configured for file downloads');
        showToast(t('docid_page.file_errors.no_config'), 'error');
        return;
      }

      // Ensure proper URL construction
      const cleanFileUrl = fileUrl.startsWith('/') ? fileUrl.substring(1) : fileUrl;
      const cleanBaseUrl = baseUrl.endsWith('/') ? baseUrl.slice(0, -1) : baseUrl;
      fullUrl = `${cleanBaseUrl}/${cleanFileUrl}`;
    }

    console.log('Opening file:', fullUrl);

    // Try to open in new tab first (better for viewing)
    try {
      const newWindow = window.open(fullUrl, '_blank');
      if (!newWindow) {
        // If popup blocked, fallback to direct navigation
        window.location.href = fullUrl;
      }
    } catch (error) {
      console.error('Error opening file:', error);

      // Fallback: try to download the file
      try {
        const link = document.createElement('a');
        link.href = fullUrl;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
      } catch (downloadError) {
        console.error('Error downloading file:', downloadError);
        showToast(t('docid_page.file_errors.unable_to_open'), 'error');
      }
    }
  };

  const handleLikeClick = () => {
    setFeatureModal(true);
  };

  const handleFeatureModalClose = () => {
    setFeatureModal(false);
  };

  // Build schema.org/ScholarlyArticle JSON-LD for SEO + Google Scholar / DataCite crawlers.
  // The backend also exposes /api/v1/publications/<id>/jsonld for direct consumers.
  const buildJsonLd = () => {
    if (!docData) return null;
    const sameAs = [];
    if (docData.doi) {
      sameAs.push(docData.doi.startsWith('http') ? docData.doi : `https://doi.org/${docData.doi}`);
    }
    if (docData.openalex_id) {
      const oid = docData.openalex_id;
      sameAs.push(oid.startsWith('http') ? oid : `https://openalex.org/${oid}`);
    }
    const authors = (docData.publication_creators || [])
      .map((c) => {
        const name = c.family_name || c.given_name || c.creator_name;
        if (!name) return null;
        const author = { '@type': 'Person', name };
        if (c.identifier && !isNationalIdCreator(c)) author.sameAs = c.identifier;
        return author;
      })
      .filter(Boolean);
    const keywords = (docData.openalex_topics || [])
      .map((t) => t?.name)
      .filter(Boolean)
      .join(', ');
    const jsonld = {
      '@context': 'https://schema.org',
      '@type': 'ScholarlyArticle',
      name: docData.document_title,
      headline: docData.document_title,
      identifier: docData.doi || undefined,
      sameAs: sameAs.length ? sameAs : undefined,
      author: authors.length ? authors : undefined,
      datePublished: docData.published || undefined,
      abstract: docData.abstract_text || undefined,
      keywords: keywords || undefined,
      citation: docData.citation_count ?? undefined,
      isAccessibleForFree: docData.open_access_status
        ? docData.open_access_status !== 'closed'
        : undefined,
    };
    Object.keys(jsonld).forEach((k) => jsonld[k] === undefined && delete jsonld[k]);
    return jsonld;
  };
  const jsonLdData = buildJsonLd();
  // Escape any "</" so a malicious title containing "</script>" cannot break out
  // of the embedded JSON-LD <script> element. JSON.stringify escapes quotes but
  // not the closing tag sequence — this is the standard mitigation.
  const jsonLdSerialised = jsonLdData
    ? JSON.stringify(jsonLdData).replace(/<\//g, '<\\/')
    : null;

  const isDocidOwner = Boolean(
    isAuthenticated &&
    docData?.user_id &&
    (String(user?.id) === String(docData.user_id) || String(user?.user_id) === String(docData.user_id))
  );

  const toggleRevealedNationalId = (index) => {
    setRevealedNationalIds((prev) => ({
      ...prev,
      [index]: !prev[index]
    }));
  };

  return (
    <Box sx={{  minHeight: '100vh', backgroundColor: 'background.content' }}>
      {jsonLdSerialised && (
        <script
          type="application/ld+json"
          // eslint-disable-next-line react/no-danger
          dangerouslySetInnerHTML={{ __html: jsonLdSerialised }}
        />
      )}
      <Container maxWidth="xl" sx={{ py: 4 }}>
        <Grid container spacing={3}>
          {/* Main Content */}
          <Grid item xs={12} md={8}>
            <Paper elevation={0} sx={{ p: 3, borderRadius: 2, boxShadow: '0 2px 8px rgba(0,0,0,0.05)', bgcolor: 'background.paper' }}>
              {/* Header: User Info */}
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 2, justifyContent: 'space-between' }}>
                <Box sx={{ display: 'flex', alignItems: 'center' }}>
                  <Avatar src={docData.avatar || '/default-avatar.png'} alt={docData.owner} sx={{ width: 48, height: 48, mr: 2 }} />
                  <Box>
                    <Typography fontWeight={600}>{docData.owner}</Typography>
                    {docData.collection_name && (
                      <Typography variant="body2" color="text.secondary" sx={{ fontSize: '0.8rem', lineHeight: 1.3 }}>
                        {docData.collection_name}
                      </Typography>
                    )}
                    <Typography variant="caption" color="text.secondary">
                      {formatDate(docData.published_isoformat || docData.published)}
                    </Typography>
                  </Box>
                </Box>
                <IconButton
                  onClick={() => setFeatureModal(true)}
                  sx={{ ml: 2 }}
                >
                  <MoreVertIcon />
                </IconButton>
              </Box>
              {/* Title */}
              <Typography align="left" variant="h5" color="primary" fontWeight={600} mb={1}>
                {docData.document_title}
              </Typography>
              <Typography align="left" variant="subtitle1" color="text.secondary" mb={2}>
                DOCiD: {formatDocIdForDisplay(docData.document_docid || docData.docid)}
              </Typography>
              {docData.handle_url && (
                <Box display="flex" justifyContent="flex-start" mb={2}>
                  <Link
                    href={docData.handle_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    sx={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 0.5,
                      color: 'primary.main',
                      textDecoration: 'none',
                      '&:hover': {
                        textDecoration: 'underline'
                      }
                    }}
                  >
                    <Typography variant="body2">
                      View in Repository
                    </Typography>
                    <OpenInNewIcon sx={{ fontSize: 16 }} />
                  </Link>
                </Box>
              )}
              {/* Enrichment Metadata Badges */}
              {(docData.open_access_status || docData.citation_count != null || docData.openalex_topics?.length > 0) && (
                <Box display="flex" flexWrap="wrap" gap={1} mb={2} alignItems="center">
                  {docData.open_access_status && (
                    <Chip
                      label={getOpenAccessLabel(docData.open_access_status)}
                      size="small"
                      component={docData.open_access_url ? 'a' : 'span'}
                      href={docData.open_access_url || undefined}
                      target="_blank"
                      clickable={!!docData.open_access_url}
                      sx={{ bgcolor: getOpenAccessColor(docData.open_access_status), color: '#fff', fontWeight: 600 }}
                    />
                  )}
                  {docData.citation_count != null && (
                    <Chip label={`${docData.citation_count} citations`} size="small" variant="outlined" />
                  )}
                  {docData.influential_citation_count > 0 && (
                    <Chip label={`${docData.influential_citation_count} influential`} size="small" variant="outlined" color="primary" />
                  )}
                  {docData.openalex_topics?.slice(0, 3).map((topic, topicIndex) => (
                    <Chip key={topicIndex} label={topic.name} size="small" variant="outlined" color="secondary" />
                  ))}
                </Box>
              )}
              {/* Main Image */}
              <Box
                display="flex"
                justifyContent="center"
                mb={2}
                sx={{
                  width: '100%',
                  bgcolor: '#f5f5f5',
                  borderRadius: 2,
                  overflow: 'hidden'
                }}
              >
                <img
                  src={docData.publication_poster_url
                    ? (docData.publication_poster_url.startsWith('http')
                      ? docData.publication_poster_url
                      : `${process.env.NEXT_PUBLIC_UPLOAD_BASE_URL || ''}/${docData.publication_poster_url}`)
                    : '/assets/images/logo2.png' /* no thumbnail: placeholder, not the owner's profile photo */}
                  alt="DOCiD"
                  onError={(e) => { e.currentTarget.src = '/assets/images/logo2.png'; }}
                  style={{
                    maxWidth: '100%',
                    maxHeight: '600px',
                    height: 'auto',
                    display: 'block',
                    margin: '0 auto',
                    objectFit: 'contain'
                  }}
                />
              </Box>
              {/* Description */}
              <Typography align="left" mb={2} dangerouslySetInnerHTML={{ __html: sanitizeRichText(docData.document_description) }} />
              {/* Abstract (from Semantic Scholar / OpenAlex enrichment) */}
              {docData.abstract_text && (
                <Box mb={2} p={2} bgcolor="grey.50" borderRadius={2}>
                  <Typography variant="subtitle2" fontWeight={600} mb={0.5}>Abstract</Typography>
                  <Typography variant="body2" color="text.secondary">
                    {docData.abstract_text}
                  </Typography>
                </Box>
              )}
              {/* Like, View, Share Row */}
              <Box display="flex" justifyContent="space-between" alignItems="center" gap={4} mb={2}>
                <Button startIcon={<ThumbUpOutlined sx={{ fontSize: 80 }} />} size="large" onClick={handleLikeClick}>0</Button>
                <Button startIcon={<CommentIcon sx={{ fontSize: 80 }} />} size="large" onClick={handleCommentsModalOpen}>{getTotalCommentCount()}</Button>
                <Button startIcon={<VisibilityOutlined sx={{ fontSize: 80 }} />} size="large">{stats.views}</Button>
                <Button startIcon={<SendIcon sx={{ fontSize: 80 }} />} size="large" onClick={handleShareClick}>{t('docid_page.share')}</Button>
              </Box>
              <Popover
                open={open}
                anchorEl={anchorEl}
                onClose={handleShareClose}
                anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
                transformOrigin={{ vertical: 'top', horizontal: 'center' }}
              >
                <Box sx={{ display: 'flex', p: 2, gap: 2 }}>
                  <Tooltip title="Share via Email" arrow>
                    <IconButton 
                      aria-label="email"
                      onClick={handleEmailShare}
                      sx={{ 
                        '&:hover': { bgcolor: '#EA433533' },
                        '& .MuiSvgIcon-root': { color: '#EA4335' }
                      }}
                    >
                      <EmailIcon fontSize="large" />
                    </IconButton>
                  </Tooltip>
                  <Tooltip title="Share on Facebook" arrow>
                    <IconButton 
                      aria-label="facebook"
                      onClick={handleFacebookShare}
                      sx={{ 
                        '&:hover': { bgcolor: '#1877F233' },
                        '& .MuiSvgIcon-root': { color: '#1877F2' }
                      }}
                    >
                      <FacebookIcon fontSize="large" />
                    </IconButton>
                  </Tooltip>
                  <Tooltip title="Share on Twitter" arrow>
                    <IconButton 
                      aria-label="twitter"
                      onClick={handleTwitterShare}
                      sx={{ 
                        '&:hover': { bgcolor: '#1DA1F233' },
                        '& .MuiSvgIcon-root': { color: '#1DA1F2' }
                      }}
                    >
                      <TwitterIcon fontSize="large" />
                    </IconButton>
                  </Tooltip>
                  <Tooltip title="Share on WhatsApp" arrow>
                    <IconButton 
                      aria-label="whatsapp"
                      onClick={handleWhatsAppShare}
                      sx={{ 
                        '&:hover': { bgcolor: '#25D36633' },
                        '& .MuiSvgIcon-root': { color: '#25D366' }
                      }}
                    >
                      <WhatsAppIcon fontSize="large" />
                    </IconButton>
                  </Tooltip>
                  <Tooltip title="Share on LinkedIn" arrow>
                    <IconButton 
                      aria-label="linkedin"
                      onClick={handleLinkedInShare}
                      sx={{ 
                        '&:hover': { bgcolor: '#0A66C233' },
                        '& .MuiSvgIcon-root': { color: '#0A66C2' }
                      }}
                    >
                      <LinkedInIcon fontSize="large" />
                    </IconButton>
                  </Tooltip>
                  <Tooltip title="Copy Link" arrow>
                    <IconButton 
                      aria-label="copy link"
                      onClick={handleCopyLink}
                      sx={{ 
                        '&:hover': { bgcolor: '#75757533' },
                        '& .MuiSvgIcon-root': { color: '#757575' }
                      }}
                    >
                      <ContentCopyIcon fontSize="large" />
                    </IconButton>
                  </Tooltip>
                </Box>
              </Popover>
              {/* Feature Not Available Modal */}
              <Dialog
                open={featureModal}
                onClose={handleFeatureModalClose}
                maxWidth="xs"
                PaperProps={{
                  sx: {
                    borderRadius: 2,
                    p: 2
                  }
                }}
              >
                <Box sx={{ 
                  display: 'flex', 
                  flexDirection: 'column', 
                  alignItems: 'center',
                  textAlign: 'center',
                  p: 2 
                }}>
                  <InfoOutlined 
                    sx={{ 
                      fontSize: 48, 
                      color: 'primary.main',
                      mb: 2,
                      p: 1,
                      borderRadius: '50%',
                      border: 2,
                      borderColor: 'primary.main'
                    }} 
                  />
                  <Typography variant="body1" sx={{ mb: 2 }}>
                    {t('docid_page.feature_modal.message')}
                  </Typography>
                  <Button 
                    variant="contained" 
                    onClick={handleFeatureModalClose}
                    sx={{ minWidth: 100 }}
                  >
                    {t('docid_page.feature_modal.ok')}
                  </Button>
                </Box>
              </Dialog>
              
              {/* Comments Modal */}
              <Dialog
                open={commentsModalOpen}
                onClose={handleCommentsModalClose}
                maxWidth="md"
                fullWidth
                PaperProps={{
                  sx: {
                    borderRadius: 2,
                    maxHeight: '80vh',
                    bgcolor: 'background.paper'
                  }
                }}
              >
                <DialogTitle sx={{ 
                  display: 'flex', 
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  bgcolor: 'primary.main',
                  color: 'primary.contrastText',
                  borderBottom: '1px solid rgba(0,0,0,0.1)',
                  py: 2
                }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                    <CommentIcon />
                    <Typography variant="h6" fontWeight={600}>
                      {t('docid_page.comments.count', { count: getTotalCommentCount() })}
                    </Typography>
                  </Box>
                  <IconButton
                    aria-label="close"
                    onClick={handleCommentsModalClose}
                    sx={{ color: 'primary.contrastText' }}
                  >
                    <CloseIcon />
                  </IconButton>
                </DialogTitle>
                <DialogContent sx={{ p: 0, bgcolor: 'background.paper' }}>
                  {commentsLoading ? (
                    <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '200px' }}>
                      <CircularProgress />
                    </Box>
                  ) : comments.length === 0 ? (
                    <Box sx={{ textAlign: 'center', py: 6, bgcolor: 'background.paper' }}>
                      <CommentIcon sx={{ fontSize: 64, color: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.300', mb: 2 }} />
                      <Typography variant="h6" color="text.secondary" mb={1}>
                        {t('docid_page.comments.no_comments')}
                      </Typography>
                      <Typography variant="body2" color="text.secondary">
                        {t('docid_page.comments.be_first')}
                      </Typography>
                    </Box>
                  ) : (
                    <Box sx={{ p: 2, bgcolor: 'background.paper' }}>
                      {/* Add New Comment Section */}
                      <Box sx={{ mb: 3, p: 2, borderRadius: 2, bgcolor: theme.palette.mode === 'dark' ? '#141a3a' : 'grey.50', border: '1px solid', borderColor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.200' }}>
                        {/* Error Message */}
                        {commentError && (
                          <Box sx={{ mb: 2, p: 1.5, borderRadius: 1, bgcolor: 'error.light', border: '1px solid', borderColor: 'error.main' }}>
                            <Typography variant="body2" color="error.dark" sx={{ fontWeight: 500 }}>
                              ⚠️ {commentError}
                            </Typography>
                          </Box>
                        )}
                        
                        {/* Success Message */}
                        {commentSuccess && (
                          <Box sx={{ mb: 2, p: 1.5, borderRadius: 1, bgcolor: 'success.light', border: '1px solid', borderColor: 'success.main' }}>
                            <Typography variant="body2" color="success.dark" sx={{ fontWeight: 500 }}>
                              ✅ {commentSuccess}
                            </Typography>
                          </Box>
                        )}
                        
                        <TextField
                          placeholder={t('docid_page.comments.placeholder')}
                          fullWidth
                          size="medium"
                          multiline
                          minRows={3}
                          value={comment}
                          onChange={e => setComment(e.target.value)}
                          sx={{ 
                            mb: 2,
                            '& .MuiOutlinedInput-root': {
                              bgcolor: 'background.paper',
                              borderRadius: 2,
                              fontSize: '0.95rem',
                              '&:hover .MuiOutlinedInput-notchedOutline': {
                                borderColor: 'primary.main',
                              },
                              '&.Mui-focused .MuiOutlinedInput-notchedOutline': {
                                borderColor: 'primary.main',
                                borderWidth: 2,
                              },
                              '& .MuiOutlinedInput-input': {
                                color: 'text.primary'
                              }
                            }
                          }}
                        />
                        <Box sx={{ display: 'flex', justifyContent: 'flex-end' }}>
                          <Button
                            variant="contained"
                            endIcon={commentLoading ? <CircularProgress size={20} color="inherit" /> : <SendIcon />}
                            size="medium"
                            sx={{ 
                              textTransform: 'none',
                              fontWeight: 600,
                              px: 4,
                              py: 1,
                              borderRadius: 2,
                              bgcolor: 'primary.main',
                              '&:hover': {
                                bgcolor: 'primary.dark',
                                transform: 'translateY(-1px)',
                                boxShadow: '0 4px 12px rgba(0,0,0,0.2)'
                              },
                              '&:disabled': {
                                bgcolor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.300'
                              }
                            }}
                            onClick={handleCommentSubmit}
                            disabled={commentLoading || !comment.trim()}
                          >
                            {commentLoading ? t('docid_page.comments.posting') : t('docid_page.comments.post_comment')}
                          </Button>
                        </Box>
                      </Box>

                      {/* Comments List */}
                      <Box sx={{ maxHeight: '400px', overflowY: 'auto', pr: 1 }}>
                        {comments.map((comment, index) => (
                          <Box key={comment.id || index} sx={{ mb: 2 }}>
                            {/* Main Comment */}
                            <Box
                              sx={{
                                p: 2,
                                borderRadius: 2,
                                bgcolor: theme.palette.mode === 'dark' ? '#141a3a' : 'grey.50',
                                border: '1px solid',
                                borderColor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.200',
                                transition: 'all 0.2s ease-in-out',
                                '&:hover': {
                                  bgcolor: theme.palette.mode === 'dark' ? '#1e2756' : 'grey.100',
                                  borderColor: 'primary.light',
                                  transform: 'translateY(-1px)',
                                  boxShadow: '0 2px 8px rgba(0,0,0,0.08)'
                                }
                              }}
                            >
                              <Box sx={{ display: 'flex', gap: 2 }}>
                                <Avatar 
                                  src={comment.user_avatar || '/default-avatar.png'} 
                                  alt={comment.user_name}
                                  sx={{
                                    width: 44,
                                    height: 44,
                                    border: '2px solid',
                                    borderColor: 'primary.light'
                                  }}
                                />
                                <Box sx={{ flex: 1, minWidth: 0 }}>
                                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1 }}>
                                    <Typography 
                                      variant="subtitle1" 
                                      fontWeight={600}
                                      color="primary.main"
                                      sx={{ fontSize: '0.95rem' }}
                                    >
                                      {comment.user_name}
                                    </Typography>
                                    <Typography 
                                      variant="caption" 
                                      color="text.secondary"
                                      sx={{
                                        bgcolor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.100',
                                        px: 1,
                                        py: 0.5,
                                        borderRadius: 1,
                                        fontSize: '0.75rem'
                                      }}
                                    >
                                      {formatCommentDate(comment.created_at)}
                                    </Typography>
                                  </Box>
                                  <Typography 
                                    variant="body1" 
                                    sx={{ 
                                      mb: 2,
                                      lineHeight: 1.6,
                                      color: 'text.primary'
                                    }}
                                  >
                                    {comment.comment_text}
                                  </Typography>
                                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
                                    <Button 
                                      size="small" 
                                      onClick={() => handleReplyClick(comment.id)}
                                      startIcon={<CommentIcon sx={{ fontSize: 16 }} />}
                                      sx={{ 
                                        textTransform: 'none', 
                                        fontSize: '0.8rem',
                                        fontWeight: 500,
                                        color: 'primary.main',
                                        '&:hover': {
                                          bgcolor: 'primary.light',
                                          color: 'white'
                                        }
                                      }}
                                    >
                                      Reply
                                    </Button>
                                    
                                    {/* Replies Toggle Button */}
                                    {comment.replies && comment.replies.length > 0 && (
                                      <Button
                                        size="small"
                                        onClick={() => toggleRepliesExpansion(comment.id)}
                                        sx={{
                                          textTransform: 'none',
                                          fontSize: '0.8rem',
                                          fontWeight: 500,
                                          color: 'text.secondary',
                                          '&:hover': {
                                            bgcolor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.200',
                                            color: 'text.primary'
                                          }
                                        }}
                                      >
                                        {expandedReplies.has(comment.id) 
                                          ? `🔽 Hide ${comment.replies.length} ${comment.replies.length === 1 ? 'reply' : 'replies'}`
                                          : `💬 View ${comment.replies.length} ${comment.replies.length === 1 ? 'reply' : 'replies'}`
                                        }
                                      </Button>
                                    )}
                                  </Box>
                                </Box>
                              </Box>
                            </Box>

                            {/* Reply Input */}
                            {replyingTo === comment.id && (
                              <Box 
                                sx={{ 
                                  ml: 6, 
                                  mr: 1, 
                                  mt: 2,
                                  p: 2,
                                  borderRadius: 2,
                                  bgcolor: theme.palette.mode === 'dark' ? 'primary.dark' : 'primary.light',
                                  border: '1px solid',
                                  borderColor: 'primary.main'
                                }}
                              >
                                <TextField
                                  placeholder={`Reply to ${comment.user_name}...`}
                                  fullWidth
                                  size="small"
                                  multiline
                                  minRows={3}
                                  value={replyText}
                                  onChange={(e) => setReplyText(e.target.value)}
                                  sx={{ 
                                    mb: 2,
                                    '& .MuiOutlinedInput-root': {
                                      bgcolor: 'background.paper',
                                      borderRadius: 2,
                                      '&:hover .MuiOutlinedInput-notchedOutline': {
                                        borderColor: 'primary.main',
                                      },
                                      '& .MuiOutlinedInput-input': {
                                        color: 'text.primary'
                                      }
                                    }
                                  }}
                                />
                                <Box sx={{ display: 'flex', gap: 1, justifyContent: 'flex-end' }}>
                                  <Button
                                    size="small"
                                    onClick={handleCancelReply}
                                    sx={{
                                      textTransform: 'none',
                                      color: 'text.secondary',
                                      '&:hover': {
                                        bgcolor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.200'
                                      }
                                    }}
                                  >
                                    Cancel
                                  </Button>
                                  <Button
                                    variant="contained"
                                    size="small"
                                    onClick={() => handleReplySubmit(comment.id)}
                                    disabled={commentLoading || !replyText.trim()}
                                    sx={{
                                      textTransform: 'none',
                                      fontWeight: 600,
                                      px: 3,
                                      borderRadius: 2,
                                      bgcolor: 'primary.main',
                                      '&:hover': {
                                        bgcolor: 'primary.dark'
                                      }
                                    }}
                                  >
                                    {commentLoading ? <CircularProgress size={16} color="inherit" /> : 'Reply'}
                                  </Button>
                                </Box>
                              </Box>
                            )}

                            {/* Replies - Show when expanded */}
                            {comment.replies && comment.replies.length > 0 && expandedReplies.has(comment.id) && (
                              <Box sx={{ ml: 6, mt: 2 }}>
                                {comment.replies.map((reply, replyIndex) => (
                                  <Box
                                    key={reply.id || replyIndex}
                                    sx={{
                                      p: 2,
                                      mb: 1.5,
                                      borderRadius: 2,
                                      bgcolor: theme.palette.mode === 'dark' ? '#0d1b3a' : 'white',
                                      border: '1px solid',
                                      borderColor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.300',
                                      borderLeft: '3px solid',
                                      borderLeftColor: 'primary.light',
                                      transition: 'all 0.2s ease-in-out',
                                      '&:hover': {
                                        bgcolor: theme.palette.mode === 'dark' ? '#141a3a' : 'grey.50',
                                        borderLeftColor: 'primary.main',
                                        transform: 'translateX(4px)',
                                        boxShadow: '0 2px 8px rgba(0,0,0,0.08)'
                                      }
                                    }}
                                  >
                                    <Box sx={{ display: 'flex', gap: 1.5 }}>
                                      <Avatar 
                                        src={reply.user_avatar || '/default-avatar.png'} 
                                        alt={reply.user_name}
                                        sx={{ 
                                          width: 36, 
                                          height: 36,
                                          border: '2px solid',
                                          borderColor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.300'
                                        }}
                                      />
                                      <Box sx={{ flex: 1, minWidth: 0 }}>
                                        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.5 }}>
                                          <Typography 
                                            variant="subtitle2" 
                                            fontWeight={600} 
                                            fontSize="0.85rem"
                                            color="primary.main"
                                          >
                                            {reply.user_name}
                                          </Typography>
                                          <Typography 
                                            variant="caption" 
                                            color="text.secondary"
                                            sx={{
                                              bgcolor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.100',
                                              px: 0.8,
                                              py: 0.3,
                                              borderRadius: 0.8,
                                              fontSize: '0.7rem'
                                            }}
                                          >
                                            {formatCommentDate(reply.created_at)}
                                          </Typography>
                                        </Box>
                                        <Typography 
                                          variant="body2" 
                                          fontSize="0.85rem" 
                                          sx={{ 
                                            lineHeight: 1.5,
                                            color: 'text.primary'
                                          }}
                                        >
                                          {reply.comment_text}
                                        </Typography>
                                      </Box>
                                    </Box>
                                  </Box>
                                ))}
                              </Box>
                            )}
                          </Box>
                        ))}
                      </Box>
                    </Box>
                  )}
                </DialogContent>
              </Dialog>
              
              {/* Local Contexts TK/BC Labels Section — hidden when no labels attached.
                  Supports ?lc_demo=<project_uuid> query param to preview an LC Hub
                  project on any DOCiD without a full attach flow. */}
              {publicationId && (
                lcDemoProjectId
                  ? <LocalContextsLabels projectId={lcDemoProjectId} />
                  : <LocalContextsLabels publicationId={publicationId} />
              )}

              {/* Sections */}
              {sectionData.map((section, idx) => (
                <Box key={section.label} display="flex" alignItems="center" justifyContent="space-between" mb={2} p={2} borderRadius={2} bgcolor='theme.content'>
                  <Box>
                    <Typography fontWeight={600}>{section.label}</Typography>
                    {section.type === 'organizations' ? (
                      <Typography variant="caption">
                        {t('docid_page.sections.number_of', { label: t('docid_page.sections.organizations'), count: docData?.publication_organizations?.length || 0 })}
                        {(docData?.research_resources?.length || 0) > 0 && ` · Research Resources: ${docData.research_resources.length}`}
                      </Typography>
                    ) : (
                      <Typography variant="caption">{t('docid_page.sections.number_of', { label: section.label, count: section.count })}</Typography>
                    )}
                  </Box>
                  <Button
                    variant="contained"
                    size="small"
                    endIcon={<VisibilityOutlined />}
                    onClick={() => handleViewSection(section)}
                    disabled={section.count === 0}
                  >
                    {t('docid_page.sections.view')}
                  </Button>
              </Box>
              ))}

              {/* Modal for viewing section details */}
              <Dialog
                open={modalOpen}
                onClose={handleCloseModal}
                maxWidth="md"
                fullWidth
                PaperProps={{
                  sx: {
                    bgcolor: 'background.paper',
                  }
                }}
              >
                <DialogTitle sx={{ 
                  display: 'flex', 
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  bgcolor: 'primary.main',
                  color: 'primary.contrastText',
                  borderBottom: '1px solid rgba(0,0,0,0.1)'
                }}>
                  {selectedSection?.label}
                  <IconButton
                    aria-label="close"
                    onClick={handleCloseModal}
                    sx={{ color: 'primary.contrastText' }}
                  >
                    <CloseIcon />
                  </IconButton>
                </DialogTitle>
                <DialogContent sx={{ p: 0 }}>
                  {(selectedSection?.type === 'publications' || selectedSection?.type === 'documents') && (
                    <List sx={{ width: '100%', p: 0 }}>
                      {selectedSection.data.map((item, index) => (
                        <Box key={index} sx={{ p: 3, borderBottom: '1px solid rgba(0,0,0,0.1)' }}>
                          <Box sx={{ display: 'flex', gap: 2, mb: 2 }}>
                            <Typography color="primary">{index + 1}.</Typography>
                            <Box sx={{ flex: 1 }}>
                              <Typography variant="subtitle1" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.title_field')}
                              </Typography>
                              <TextField
                                fullWidth
                                value={item.title}
                                InputProps={{
                                  readOnly: true,
                                  disableUnderline: true,
                                }}
                                variant="filled"
                                size="small"
                                sx={{ mb: 2, '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                              />

                              <Box sx={{ display: 'flex', gap: 2, mb: 2, alignItems: 'center' }}>
                                <Button
                                  variant="contained"
                                  fullWidth
                                  onClick={() => handleDownloadFile(item, selectedSection?.type === 'documents' ? 'document' : 'file')}
                                  color="primary"
                                >
                                  {item.file_type === 'video/external' ? 'Watch Video' : t('docid_page.modal.view_file')}
                                </Button>
                                <Box sx={{
                                  minWidth: '100px',
                                  textAlign: 'center',
                                  bgcolor: 'primary.light',
                                  color: 'primary.contrastText',
                                  py: 1,
                                  px: 2,
                                  borderRadius: 1
                                }}>
                                  <Typography variant="body2" sx={{ fontWeight: 600 }}>
                                    {getDownloadCount(item.id, selectedSection?.type === 'documents')} downloads
                                  </Typography>
                                </Box>
                              </Box>

                              {selectedSection?.type === 'publications' && (
                                <Grid container spacing={2}>
                                  <Grid item xs={12} sm={6}>
                                    <Typography variant="subtitle1" sx={{ mb: 1, fontWeight: 600 }}>
                                      {t('assign_docid.publications_form.publication_type')}
                                    </Typography>
                                    <TextField
                                      fullWidth
                                      value={publicationTypeNames[item.publication_type_id] || '—'}
                                      InputProps={{ readOnly: true, disableUnderline: true }}
                                      variant="filled"
                                      size="small"
                                      sx={{ mb: 2, '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                    />
                                  </Grid>
                                  <Grid item xs={12} sm={6}>
                                    <Typography variant="subtitle1" sx={{ mb: 1, fontWeight: 600 }}>
                                      Publication Date
                                    </Typography>
                                    <TextField
                                      fullWidth
                                      // Per-file date once the backend returns it; until then the DOCiD's own date.
                                      value={formatPublicationDate(item.publication_date || docData?.publication_date) || 'Not specified'}
                                      InputProps={{ readOnly: true, disableUnderline: true }}
                                      variant="filled"
                                      size="small"
                                      sx={{ mb: 2, '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                    />
                                  </Grid>
                                </Grid>
                              )}

                              <Typography variant="subtitle1" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.description_field')}
              </Typography>
                              <Box
                                sx={{
                                  mb: 2,
                                  p: 1.5,
                                  bgcolor: 'action.hover',
                                  borderRadius: 1,
                                  '& p': { m: 0, mb: 1, '&:last-child': { mb: 0 } },
                                  '& ul, & ol': { pl: 3, my: 0.5 },
                                }}
                                dangerouslySetInnerHTML={{ __html: sanitizeRichText(item.description) }}
                              />

                              <Grid container spacing={2} sx={{ mb: 2 }}>
                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle1" sx={{ mb: 1, fontWeight: 600 }}>
                                    {t('docid_page.modal.identifier_field')}
                                  </Typography>
                                  <TextField
                                    fullWidth
                                    value={getIdentifierLabel(item.identifier)}
                                    InputProps={{
                                      readOnly: true,
                                      disableUnderline: true,
                                    }}
                                    variant="filled"
                                    size="small"
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>
                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle1" sx={{ mb: 1, fontWeight: 600 }}>
                                    {t('docid_page.modal.generated_identifier_field')}
              </Typography>
                                  <TextField
                                    fullWidth
                                    value={item.generated_identifier}
                                    InputProps={{
                                      readOnly: true,
                                      disableUnderline: true,
                                    }}
                                    variant="filled"
                                    size="small"
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>
                                {item.handle_identifier && (
                                  <Grid item xs={12} sm={6}>
                                    <Typography variant="subtitle1" sx={{ mb: 1, fontWeight: 600 }}>
                                      Handle ID
                                    </Typography>
                                    <Box display="flex" gap={1}>
                                      <TextField
                                        fullWidth
                                        value={item.handle_identifier}
                                        InputProps={{
                                          readOnly: true,
                                          disableUnderline: true,
                                        }}
                                        variant="filled"
                                        size="small"
                                        sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                      />
                                      <Button
                                        variant="contained"
                                        size="small"
                                        onClick={() => {
                                          const handleUrl = `https://dspace-demo.atmire.com/handle/${item.handle_identifier}`;
                                          window.open(handleUrl, '_blank', 'noopener,noreferrer');
                                        }}
                                        sx={{ minWidth: 'auto', px: 2 }}
                                      >
                                        View
                                      </Button>
                                    </Box>
                                  </Grid>
                                )}
                                {(() => {
                                  const objectClass = selectedSection?.type === 'documents' ? 'document' : 'file';
                                  const checksumKey = `${objectClass}:${item.id}`;
                                  const isExpanded = expandedChecksumKeys.has(checksumKey);
                                  const checksumInfo = checksumByKey ? checksumByKey[checksumKey] : null;
                                  return (
                                    <Grid item xs={12}>
                                      <Button
                                        variant="outlined"
                                        size="small"
                                        startIcon={<VerifiedUserIcon />}
                                        onClick={() => handleToggleChecksum(item, objectClass)}
                                        sx={{ mb: isExpanded ? 1.5 : 0 }}
                                      >
                                        {isExpanded ? 'Hide integrity checksum' : 'View / compare checksum'}
                                      </Button>
                                      {isExpanded && (
                                        <Box sx={{ p: 2, border: '1px solid rgba(0,0,0,0.12)', borderRadius: 1, bgcolor: 'rgba(0,0,0,0.02)' }}>
                                          {checksumLoading && !checksumByKey ? (
                                            <Typography variant="body2" color="text.secondary">Loading checksum…</Typography>
                                          ) : checksumError ? (
                                            <Typography variant="body2" color="error">{checksumError}</Typography>
                                          ) : checksumInfo && checksumInfo.checksum_status === 'failed' ? (
                                            <Typography variant="body2" color="error">
                                              ⚠ Integrity check failed for this file — the stored bytes no longer match the
                                              registered checksum. Please contact the DOCiD team before relying on this file.
                                            </Typography>
                                          ) : checksumInfo && checksumInfo.checksum_status === 'verified' && checksumInfo.checksum ? (
                                            <>
                                              <Typography variant="subtitle2" sx={{ fontWeight: 600, mb: 0.5 }}>
                                                {checksumInfo.checksum_algorithm || 'SHA-256'} checksum
                                              </Typography>
                                              <Box display="flex" gap={1} alignItems="center" sx={{ mb: 1 }}>
                                                <TextField
                                                  fullWidth
                                                  value={checksumInfo.checksum}
                                                  InputProps={{ readOnly: true, disableUnderline: true, sx: { fontFamily: 'monospace', fontSize: '0.8rem' } }}
                                                  variant="filled"
                                                  size="small"
                                                />
                                                <Button
                                                  variant="contained"
                                                  size="small"
                                                  onClick={() => {
                                                    navigator.clipboard?.writeText(checksumInfo.checksum);
                                                    showToast('Checksum copied to clipboard', 'success', { autoHideDuration: 3000 });
                                                  }}
                                                  sx={{ minWidth: 'auto', px: 2 }}
                                                >
                                                  Copy
                                                </Button>
                                              </Box>
                                              {checksumInfo.file_size ? (
                                                <Typography variant="caption" color="text.secondary" display="block">
                                                  File size: {formatByteSize(checksumInfo.file_size)}
                                                </Typography>
                                              ) : null}
                                              <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1, mb: 1.5 }}>
                                                Or verify manually: run <code>shasum -a 256 &lt;file&gt;</code> and compare to the value above.
                                              </Typography>
                                              {(() => {
                                                const verifyState = localVerifyByKey[checksumKey];
                                                return (
                                                  <Box sx={{ mt: 1, pt: 1.5, borderTop: '1px dashed rgba(0,0,0,0.15)' }}>
                                                    <Typography variant="subtitle2" sx={{ fontWeight: 600, mb: 0.5 }}>
                                                      Verify a downloaded file
                                                    </Typography>
                                                    <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1 }}>
                                                      Select your copy of this file — it is hashed in your browser (never uploaded) and compared automatically.
                                                    </Typography>
                                                    <Button variant="outlined" size="small" component="label">
                                                      Choose file to verify
                                                      <input
                                                        type="file"
                                                        hidden
                                                        onChange={(e) => handleVerifyLocalFile(checksumKey, checksumInfo.checksum, e)}
                                                      />
                                                    </Button>
                                                    {verifyState?.status === 'hashing' && (
                                                      <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
                                                        Hashing “{verifyState.fileName}”…
                                                      </Typography>
                                                    )}
                                                    {verifyState?.status === 'match' && (
                                                      <Typography variant="body2" sx={{ mt: 1, color: 'success.main', fontWeight: 600 }}>
                                                        ✓ Integrity verified — “{verifyState.fileName}” is identical to the registered file.
                                                      </Typography>
                                                    )}
                                                    {verifyState?.status === 'mismatch' && (
                                                      <Box sx={{ mt: 1 }}>
                                                        <Typography variant="body2" sx={{ color: 'error.main', fontWeight: 600 }}>
                                                          ✗ Does NOT match — this file differs from the version registered in DOCiD.
                                                        </Typography>
                                                        <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'monospace', wordBreak: 'break-all' }}>
                                                          your file: {verifyState.computed}
                                                        </Typography>
                                                      </Box>
                                                    )}
                                                    {verifyState?.status === 'error' && (
                                                      <Typography variant="body2" color="error" sx={{ mt: 1 }}>
                                                        Could not hash that file in your browser. Try the manual method above.
                                                      </Typography>
                                                    )}
                                                  </Box>
                                                );
                                              })()}
                                            </>
                                          ) : checksumInfo && checksumInfo.checksum_status === 'external_not_supported' ? (
                                            <Typography variant="body2" color="text.secondary">
                                              This is an externally-hosted object, so DOCiD cannot provide a local integrity checksum for it.
                                            </Typography>
                                          ) : (
                                            <Typography variant="body2" color="text.secondary">
                                              A checksum has not yet been generated for this file.
                                            </Typography>
                                          )}
                                        </Box>
                                      )}
                                    </Grid>
                                  );
                                })()}
                                {item.license && (
                                  <Grid item xs={12}>
                                    {/* Licence footer: one slim line at the bottom of the publication */}
                                    <Box
                                      sx={{
                                        mt: 1,
                                        pt: 1.5,
                                        borderTop: '1px solid',
                                        borderColor: 'divider',
                                        display: 'flex',
                                        alignItems: 'center',
                                        gap: 1,
                                        flexWrap: 'wrap',
                                      }}
                                    >
                                      <CopyrightIcon fontSize="small" color="action" />
                                      <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                                        Licence
                                      </Typography>
                                      <Chip
                                        size="small"
                                        color="primary"
                                        variant="outlined"
                                        label={item.license.short_name || item.license.code}
                                        sx={{ fontWeight: 600, height: 22 }}
                                      />
                                      {item.license.name && item.license.name !== item.license.short_name && (
                                        <Typography
                                          variant="caption"
                                          color="text.secondary"
                                          noWrap
                                          title={item.license.name}
                                          sx={{ flex: 1, minWidth: 0 }}
                                        >
                                          {item.license.name}
                                        </Typography>
                                      )}
                                      {item.license.url && (
                                        <Link
                                          href={item.license.url}
                                          target="_blank"
                                          rel="noopener noreferrer"
                                          variant="caption"
                                          sx={{ ml: 'auto', fontWeight: 600 }}
                                        >
                                          View terms
                                        </Link>
                                      )}
                                    </Box>
                                  </Grid>
                                )}
                                {item.rrid && (
                                  <Grid item xs={12}>
                                    <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                      Research Resource (RRID)
                                    </Typography>
                                    <Box sx={{ p: 2.5, border: '1px solid rgba(0,0,0,0.12)', borderRadius: 1, bgcolor: 'rgba(0,0,0,0.02)' }}>
                                      {item.rrid_name && (
                                        <Typography variant="subtitle2" sx={{ fontWeight: 700, mb: 1.5, color: 'text.primary' }}>
                                          {item.rrid_name}
                                        </Typography>
                                      )}
                                      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 2 }}>
                                        <Chip label={item.rrid} color="primary" variant="outlined" size="small" />
                                        {item.rrid_resource_type && (
                                          <Chip
                                            label={item.rrid_resource_type.replace(/_/g, ' ')}
                                            size="small"
                                            sx={{ textTransform: 'capitalize', bgcolor: 'rgba(0,0,0,0.06)' }}
                                          />
                                        )}
                                      </Box>
                                      {item.rrid_description && (
                                        <Typography variant="body2" sx={{ color: 'text.secondary', mb: 2, lineHeight: 1.6 }}>
                                          {item.rrid_description.length > 200
                                            ? `${item.rrid_description.substring(0, 200)}...`
                                            : item.rrid_description}
                                        </Typography>
                                      )}
                                      <Box sx={{ display: 'flex', justifyContent: 'flex-end', borderTop: '1px solid rgba(0,0,0,0.08)', pt: 1.5 }}>
                                        <Button
                                          variant="outlined"
                                          size="small"
                                          onClick={() => {
                                            if (/^RRID:[A-Za-z0-9_:]+$/.test(item.rrid)) {
                                              window.open(`https://scicrunch.org/resolver/${item.rrid}`, '_blank', 'noopener,noreferrer');
                                            }
                                          }}
                                        >
                                          View on SciCrunch
                                        </Button>
                                      </Box>
                                    </Box>
                                  </Grid>
                                )}
                              </Grid>
                            </Box>
                          </Box>
                        </Box>
                ))}
              </List>
                  )}
                  {selectedSection?.type === 'creators' && (
                    <List sx={{ width: '100%', p: 0 }}>
                      {selectedSection.data.map((item, index) => (
                        //console.log(item)
                        <Box key={index} sx={{ p: 3, borderBottom: '1px solid rgba(0,0,0,0.1)' }}>
                          <Typography variant="h6" sx={{ mb: 3 }}>
                            {t('docid_page.modal.number', { number: index + 1 })}
                          </Typography>

                          <Grid container spacing={2}>
                            {isNationalIdCreator(item) ? (
                              <>
                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                    {t('docid_page.modal.creator_fields.creator_name')}
                                  </Typography>
                                  <TextField
                                    fullWidth
                                    value={getCreatorDisplayName(item)}
                                    InputProps={{ readOnly: true, disableUnderline: true }}
                                    variant="filled"
                                    size="small"
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>

                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                    {getCreatorIdentifierLabel(item, t)}
                                  </Typography>
                                  <MaskedNationalIdField
                                    fullWidth
                                    value={item.identifier || ''}
                                    revealed={!!revealedNationalIds[index]}
                                    onToggleReveal={() => toggleRevealedNationalId(index)}
                                    showToggle={isDocidOwner && !item.identifier_masked}
                                    readOnly
                                    variant="filled"
                                    size="small"
                                    InputProps={{ disableUnderline: true }}
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>

                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                    {t('docid_page.modal.organization_fields.country')}
                                  </Typography>
                                  <TextField
                                    fullWidth
                                    value={item.country || 'N/A'}
                                    InputProps={{ readOnly: true, disableUnderline: true }}
                                    variant="filled"
                                    size="small"
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>
                              </>
                            ) : (
                              <>
                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                    {t('docid_page.modal.creator_fields.full_name')}
                                  </Typography>
                                  <TextField
                                    fullWidth
                                    value={getCreatorDisplayName(item)}
                                    InputProps={{ readOnly: true, disableUnderline: true }}
                                    variant="filled"
                                    size="small"
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>

                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                    {t('docid_page.modal.creator_fields.family_name')}
                                  </Typography>
                                  <TextField
                                    fullWidth
                                    value={item.family_name || ''}
                                    InputProps={{ readOnly: true, disableUnderline: true }}
                                    variant="filled"
                                    size="small"
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>

                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                    {t('docid_page.modal.creator_fields.given_name')}
                                  </Typography>
                                  <TextField
                                    fullWidth
                                    value={item.given_name || ''}
                                    InputProps={{ readOnly: true, disableUnderline: true }}
                                    variant="filled"
                                    size="small"
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>

                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                    {getCreatorIdentifierLabel(item, t)}
                                  </Typography>
                                  <TextField
                                    fullWidth
                                    value={item.identifier || 'ORCID'}
                                    InputProps={{ readOnly: true, disableUnderline: true }}
                                    variant="filled"
                                    size="small"
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>

                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                    {t('docid_page.modal.creator_fields.affiliation')}
                                  </Typography>
                                  <TextField
                                    fullWidth
                                    value={item.affiliation || 'N/A'}
                                    InputProps={{ readOnly: true, disableUnderline: true }}
                                    variant="filled"
                                    size="small"
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>

                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                    {t('docid_page.modal.creator_fields.role')}
                                  </Typography>
                                  <TextField
                                    fullWidth
                                    value={getRoleName(item.role)}
                                    InputProps={{ readOnly: true, disableUnderline: true }}
                                    variant="filled"
                                    size="small"
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>
                              </>
                            )}
                          </Grid>
                        </Box>
                ))}
              </List>
                  )}
                  {selectedSection?.type === 'organizations' && (
                    <List sx={{ width: '100%', p: 0 }}>
                      {selectedSection.data.map((item, index) => (
                        <Box key={index} sx={{ p: 3, borderBottom: '1px solid rgba(0,0,0,0.1)' }}>
                          <Typography variant="h6" sx={{ mb: 3 }}>
                            {t('docid_page.modal.number', { number: index + 1 })}
                          </Typography>

                          <Grid container spacing={2}>
                            <Grid item xs={12} sm={6}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.organization_fields.organization_name')}
                              </Typography>
                              <TextField
                                fullWidth
                                value={item.name || ''}
                                InputProps={{ readOnly: true, disableUnderline: true }}
                                variant="filled"
                                size="small"
                                sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                              />
                            </Grid>

                            <Grid item xs={12} sm={6}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.organization_fields.organization_type')}
                              </Typography>
                              <TextField
                                fullWidth
                                value={item.type || ''}
                                InputProps={{ readOnly: true, disableUnderline: true }}
                                variant="filled"
                                size="small"
                                sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                              />
                            </Grid>

                            <Grid item xs={12} sm={6}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.organization_fields.other_name')}
                              </Typography>
                              <TextField
                                fullWidth
                                value={item.other_name || ''}
                                InputProps={{ readOnly: true, disableUnderline: true }}
                                variant="filled"
                                size="small"
                                sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                              />
                            </Grid>

                            <Grid item xs={12} sm={6}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.organization_fields.country')}
                              </Typography>
                              <TextField
                                fullWidth
                                value={item.country || ''}
                                InputProps={{ readOnly: true, disableUnderline: true }}
                                variant="filled"
                                size="small"
                                sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                              />
                            </Grid>

                            {item.identifier && (
                              <>
                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                    Identifier Type
                                  </Typography>
                                  <TextField
                                    fullWidth
                                    value={IDENTIFIER_TYPE_LABELS[item.identifier_type] || (item.identifier_type ? item.identifier_type.toUpperCase() : 'Identifier')}
                                    InputProps={{ readOnly: true, disableUnderline: true }}
                                    variant="filled"
                                    size="small"
                                    sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                  />
                                </Grid>
                                <Grid item xs={12} sm={6}>
                                  <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                    Identifier
                                  </Typography>
                                  <Box display="flex" gap={1}>
                                    <TextField
                                      fullWidth
                                      value={item.identifier}
                                      InputProps={{ readOnly: true, disableUnderline: true }}
                                      variant="filled"
                                      size="small"
                                      sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                    />
                                    {/^https?:\/\//i.test(item.identifier) && (
                                      <Button
                                        variant="contained"
                                        size="small"
                                        onClick={() => window.open(item.identifier, '_blank', 'noopener,noreferrer')}
                                        sx={{ minWidth: 'auto', px: 2 }}
                                      >
                                        View
                                      </Button>
                                    )}
                                  </Box>
                                </Grid>
                              </>
                            )}
                            {item.rrid && (
                              <Grid item xs={12}>
                                <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                  Research Resource (RRID)
                                </Typography>
                                <Box sx={{ p: 2.5, border: '1px solid rgba(0,0,0,0.12)', borderRadius: 1, bgcolor: 'rgba(0,0,0,0.02)' }}>
                                  {item.rrid_name && (
                                    <Typography variant="subtitle2" sx={{ fontWeight: 700, mb: 1.5, color: 'text.primary' }}>
                                      {item.rrid_name}
                                    </Typography>
                                  )}
                                  <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 2 }}>
                                    <Chip label={item.rrid} color="primary" variant="outlined" size="small" />
                                    {item.rrid_resource_type && (
                                      <Chip
                                        label={item.rrid_resource_type.replace(/_/g, ' ')}
                                        size="small"
                                        sx={{ textTransform: 'capitalize', bgcolor: 'rgba(0,0,0,0.06)' }}
                                      />
                                    )}
                                  </Box>
                                  {item.rrid_description && (
                                    <Typography variant="body2" sx={{ color: 'text.secondary', mb: 2, lineHeight: 1.6 }}>
                                      {item.rrid_description.length > 200
                                        ? `${item.rrid_description.substring(0, 200)}...`
                                        : item.rrid_description}
                                    </Typography>
                                  )}
                                  <Box sx={{ display: 'flex', justifyContent: 'flex-end', borderTop: '1px solid rgba(0,0,0,0.08)', pt: 1.5 }}>
                                    <Button
                                      variant="outlined"
                                      size="small"
                                      onClick={() => {
                                        if (/^RRID:[A-Za-z0-9_:]+$/.test(item.rrid)) {
                                          window.open(`https://scicrunch.org/resolver/${item.rrid}`, '_blank', 'noopener,noreferrer');
                                        }
                                      }}
                                    >
                                      View on SciCrunch
                                    </Button>
                                  </Box>
                                </Box>
                              </Grid>
                            )}
                          </Grid>
                        </Box>
                      ))}
                    </List>
                  )}
                  {selectedSection?.type === 'organizations' && docData?.research_resources?.length > 0 && (
                    <>
                      <Box sx={{ px: 3, pt: 2, pb: 1, borderTop: '2px solid rgba(0,0,0,0.08)' }}>
                        <Typography variant="h6" sx={{ fontWeight: 700 }}>
                          Research Resources (RRID)
                        </Typography>
                      </Box>
                      <List sx={{ width: '100%', p: 0 }}>
                        {docData.research_resources.map((item, index) => (
                          <Box key={item.id || index} sx={{ p: 3, borderBottom: '1px solid rgba(0,0,0,0.1)' }}>
                            <Typography variant="h6" sx={{ mb: 2, fontWeight: 600 }}>
                              {item.rrid_name || item.rrid}
                            </Typography>

                            <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 2 }}>
                              {item.rrid && (
                                <Chip
                                  label={item.rrid}
                                  color="primary"
                                  variant="outlined"
                                  size="small"
                                />
                              )}
                              {item.rrid_resource_type && (
                                <Chip
                                  label={item.rrid_resource_type.replace(/_/g, ' ')}
                                  size="small"
                                  sx={{ textTransform: 'capitalize' }}
                                />
                              )}
                            </Box>

                            {item.rrid_description && (
                              <Typography variant="body2" sx={{ mb: 2, color: 'text.secondary', lineHeight: 1.6 }}>
                                {item.rrid_description.length > 300
                                  ? `${item.rrid_description.substring(0, 300)}...`
                                  : item.rrid_description}
                              </Typography>
                            )}

                            <Box sx={{ display: 'flex', justifyContent: 'flex-end', borderTop: '1px solid rgba(0,0,0,0.08)', pt: 1.5, mt: 1 }}>
                              <Button
                                variant="outlined"
                                size="small"
                                onClick={() => {
                                  if (/^RRID:[A-Za-z0-9_:]+$/.test(item.rrid)) {
                                    window.open(`https://scicrunch.org/resolver/${item.rrid}`, '_blank', 'noopener,noreferrer');
                                  }
                                }}
                              >
                                View on SciCrunch
                              </Button>
                            </Box>
                          </Box>
                        ))}
                      </List>
                    </>
                  )}
                  {selectedSection?.type === 'funders' && (
                    <List sx={{ width: '100%', p: 0 }}>
                      {selectedSection.data.map((item, index) => (
                        <Box key={index} sx={{ p: 3, borderBottom: '1px solid rgba(0,0,0,0.1)' }}>
                          <Typography variant="h6" sx={{ mb: 3 }}>
                            {t('docid_page.modal.number', { number: index + 1 })}
                          </Typography>

                          <Grid container spacing={2}>
                            <Grid item xs={12} sm={6}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.funder_fields.organization_name')}
                              </Typography>
                              <TextField
                                fullWidth
                                value={item.name || ''}
                                InputProps={{ readOnly: true, disableUnderline: true }}
                                variant="filled"
                                size="small"
                                sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                              />
                            </Grid>

                            <Grid item xs={12} sm={6}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.funder_fields.organization_type')}
                              </Typography>
                              <TextField
                                fullWidth
                                value="Funder"
                                InputProps={{ readOnly: true, disableUnderline: true }}
                                variant="filled"
                                size="small"
                                sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                              />
                            </Grid>

                            <Grid item xs={12} sm={6}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.funder_fields.other_name')}
                              </Typography>
                              <TextField
                                fullWidth
                                value={item.other_name || ''}
                                InputProps={{ readOnly: true, disableUnderline: true }}
                                variant="filled"
                                size="small"
                                sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                              />
                            </Grid>

                            <Grid item xs={12} sm={6}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.funder_fields.country')}
                              </Typography>
                              <TextField
                                fullWidth
                                value={item.country || ''}
                                InputProps={{ readOnly: true, disableUnderline: true }}
                                variant="filled"
                                size="small"
                                sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                              />
                            </Grid>
                          </Grid>
                        </Box>
                      ))}
                    </List>
                  )}
                  {selectedSection?.type === 'projects' && (
                    <List sx={{ width: '100%', p: 0 }}>
                      {selectedSection.data.map((item, index) => (
                        <Box key={index} sx={{ p: 3, borderBottom: '1px solid rgba(0,0,0,0.1)' }}>
                          <Typography variant="h6" sx={{ mb: 3 }}>
                            {t('docid_page.modal.number', { number: index + 1 })}
                          </Typography>

                          <Grid container spacing={2}>
                            <Grid item xs={12}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.title_field')}
                              </Typography>
                              <TextField
                                fullWidth
                                value={item.title || ''}
                                InputProps={{ readOnly: true, disableUnderline: true }}
                                variant="filled"
                                size="small"
                                sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' }, mb: 2 }}
                              />
                            </Grid>

                            <Grid item xs={12}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.description_field')}
                              </Typography>
                              <Box
                                sx={{
                                  mb: 2,
                                  p: 1.5,
                                  bgcolor: 'action.hover',
                                  borderRadius: 1,
                                  '& p': { m: 0, mb: 1, '&:last-child': { mb: 0 } },
                                  '& ul, & ol': { pl: 3, my: 0.5 },
                                }}
                                dangerouslySetInnerHTML={{ __html: sanitizeRichText(item.description) }}
                              />
                            </Grid>

                            <Grid item xs={12} sm={6}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.identifier_field')}
                              </Typography>
                              <Box display="flex" gap={1}>
                                <TextField
                                  fullWidth
                                  value={item.identifier || item.raid_url || ''}
                                  InputProps={{ readOnly: true, disableUnderline: true }}
                                  variant="filled"
                                  size="small"
                                  sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                                />
                                {/^https?:\/\//i.test(item.identifier || item.raid_url || '') && (
                                  <Button
                                    variant="contained"
                                    size="small"
                                    onClick={() => window.open(item.identifier || item.raid_url, '_blank', 'noopener,noreferrer')}
                                    sx={{ minWidth: 'auto', px: 2 }}
                                  >
                                    View
                                  </Button>
                                )}
                              </Box>
                            </Grid>

                            <Grid item xs={12} sm={6}>
                              <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
                                {t('docid_page.modal.generated_identifier_field')}
                              </Typography>
                              <TextField
                                fullWidth
                                value={item.generated_identifier || ''}
                                InputProps={{ readOnly: true, disableUnderline: true }}
                                variant="filled"
                                size="small"
                                sx={{ '& .MuiFilledInput-root': { cursor: 'default' }, '& .MuiFilledInput-input': { cursor: 'default' } }}
                              />
                            </Grid>
                          </Grid>
                        </Box>
                      ))}
                    </List>
                  )}
                  {selectedSection?.type !== 'publications' && 
                   selectedSection?.type !== 'documents' && 
                   selectedSection?.type !== 'creators' &&
                   selectedSection?.type !== 'organizations' &&
                   selectedSection?.type !== 'funders' &&
                   selectedSection?.type !== 'projects' && (
                    <List>
                      {selectedSection?.data.map((item, index) => (
                        <ListItem key={index} divider>
                          <ListItemText
                            primary={item.title || item.name || `${item.given_name} ${item.family_name}` || 'N/A'}
                            secondary={
                              <Box component="span">
                                {item.description && (
                                  <Box 
                                    component="span" 
                                    sx={{ display: 'block', color: 'text.secondary' }}
                                    dangerouslySetInnerHTML={{ __html: sanitizeRichText(item.description) }} 
                                  />
                                )}
                                {item.country && (
                                  <Box 
                                    component="span" 
                                    sx={{ display: 'block', color: 'text.secondary' }}
                                  >
                                    {t('docid_page.modal.organization_fields.country')}: {item.country}
                                  </Box>
                                )}
                                {item.role && (
                                  <Box 
                                    component="span" 
                                    sx={{ display: 'block', color: 'text.secondary' }}
                                  >
                                    {t('docid_page.modal.creator_fields.role')}: {item.role}
                                  </Box>
                                )}
                              </Box>
                            }
                          />
                  </ListItem>
                ))}
              </List>
                  )}
                </DialogContent>
              </Dialog>
            </Paper>
          </Grid>
          {/* Sidebar */}
          <Grid item xs={12} md={4}>
            {/* Edit + New Version Buttons (owner only) */}
            {isAuthenticated && docData?.user_id && (String(user?.id) === String(docData.user_id) || String(user?.user_id) === String(docData.user_id)) && (
              <Paper elevation={0} sx={{ p: 3, mb: 2, borderRadius: 2, boxShadow: '0 2px 8px rgba(0,0,0,0.05)', bgcolor: 'background.paper' }}>
                <Stack spacing={1.5}>
                  <Button
                    variant="contained"
                    fullWidth
                    startIcon={<EditIcon />}
                    onClick={() => { window.location.href = `/edit-docid/${publicationId}`; }}
                    sx={{
                      bgcolor: '#2e7d32',
                      fontWeight: 600,
                      py: 1.5,
                      '&:hover': { bgcolor: '#388e3c' }
                    }}
                  >
                    Edit DOCiD
                  </Button>
                  <Button
                    variant="outlined"
                    fullWidth
                    startIcon={<AddIcon />}
                    onClick={() => { window.location.href = `/version-docid?parentId=${publicationId}`; }}
                    sx={{
                      fontWeight: 600,
                      py: 1.5,
                    }}
                  >
                    New Version
                  </Button>
                </Stack>
              </Paper>
            )}

            {/* Version History Section */}
            {versionHistory && (
              <Paper elevation={0} sx={{ p: 3, mb: 2, borderRadius: 2, boxShadow: '0 2px 8px rgba(0,0,0,0.05)', bgcolor: 'background.paper' }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 2 }}>
                  <HistoryIcon color="primary" />
                  <Typography fontWeight={600} color="text.primary">
                    Version History ({versionHistory.total_versions})
                  </Typography>
                </Box>
                <List sx={{ p: 0 }}>
                  {/* Parent (v1) */}
                  <ListItem
                    sx={{
                      px: 1.5, py: 1, mb: 1, borderRadius: 1,
                      bgcolor: versionHistory.parent.id === publicationId
                        ? (theme.palette.mode === 'dark' ? '#1e2756' : '#e3f2fd')
                        : 'transparent',
                      border: '1px solid',
                      borderColor: versionHistory.parent.id === publicationId ? 'primary.main' : 'divider',
                      cursor: versionHistory.parent.id !== publicationId ? 'pointer' : 'default',
                      '&:hover': versionHistory.parent.id !== publicationId ? { bgcolor: theme.palette.action.hover } : {},
                    }}
                    onClick={() => {
                      if (versionHistory.parent.id !== publicationId) {
                        window.location.href = `/docid/${formatDocIdForUrl(versionHistory.parent.document_docid)}`;
                      }
                    }}
                  >
                    <ListItemText
                      primary={
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                          <Chip label={`v${versionHistory.parent.version_number}`} size="small" color="primary" variant="outlined" />
                          <Typography variant="body2" noWrap fontWeight={versionHistory.parent.id === publicationId ? 600 : 400}>
                            {versionHistory.parent.document_title}
                          </Typography>
                          {versionHistory.parent.id === publicationId && (
                            <Chip label="Current" size="small" color="success" />
                          )}
                        </Box>
                      }
                      secondary={
                        <Typography variant="caption" color="text.secondary">
                          {versionHistory.parent.published ? new Date(versionHistory.parent.published).toLocaleDateString() : ''}
                        </Typography>
                      }
                    />
                  </ListItem>
                  {/* Version entries */}
                  {versionHistory.versions.map((versionEntry) => (
                    <ListItem
                      key={versionEntry.id}
                      sx={{
                        px: 1.5, py: 1, mb: 1, borderRadius: 1,
                        bgcolor: versionEntry.id === publicationId
                          ? (theme.palette.mode === 'dark' ? '#1e2756' : '#e3f2fd')
                          : 'transparent',
                        border: '1px solid',
                        borderColor: versionEntry.id === publicationId ? 'primary.main' : 'divider',
                        cursor: versionEntry.id !== publicationId ? 'pointer' : 'default',
                        '&:hover': versionEntry.id !== publicationId ? { bgcolor: theme.palette.action.hover } : {},
                      }}
                      onClick={() => {
                        if (versionEntry.id !== publicationId) {
                          window.location.href = `/docid/${formatDocIdForUrl(versionEntry.document_docid)}`;
                        }
                      }}
                    >
                      <ListItemText
                        primary={
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                            <Chip label={`v${versionEntry.version_number}`} size="small" color="primary" variant="outlined" />
                            <Typography variant="body2" noWrap fontWeight={versionEntry.id === publicationId ? 600 : 400}>
                              {versionEntry.document_title}
                            </Typography>
                            {versionEntry.id === publicationId && (
                              <Chip label="Current" size="small" color="success" />
                            )}
                          </Box>
                        }
                        secondary={
                          <Typography variant="caption" color="text.secondary">
                            {versionEntry.published ? new Date(versionEntry.published).toLocaleDateString() : ''}
                          </Typography>
                        }
                      />
                    </ListItem>
                  ))}
                </List>
              </Paper>
            )}

            {/* Comments Section */}
            <Paper elevation={0} sx={{ p: 3, mb: 2, borderRadius: 2, boxShadow: '0 2px 8px rgba(0,0,0,0.05)', bgcolor: 'background.paper' }}>
              <Typography fontWeight={600} mb={1} color="text.primary">{t('docid_page.comments.count', { count: getTotalCommentCount() })}</Typography>
              {commentsLoading ? (
                <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '100px' }}>
                  <CircularProgress size={20} />
                </Box>
              ) : comments.length === 0 ? (
                <Typography variant="body2" color="text.secondary" mb={2}>{t('docid_page.comments.no_comments_sidebar')}</Typography>
              ) : (
                <Box>
                  <List sx={{ width: '100%', p: 0 }}>
                    {(showAllComments ? comments : comments.slice(0, 3)).map((comment, index) => (
                      <Box key={comment.id || index}>
                        {/* Main Comment */}
                        <Box
                          sx={{
                            p: 1.5,
                            mb: 1.5,
                            borderRadius: 2,
                            bgcolor: theme.palette.mode === 'dark' ? '#141a3a' : 'grey.50',
                            border: '1px solid',
                            borderColor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.200',
                            transition: 'all 0.2s ease-in-out',
                            '&:hover': {
                              bgcolor: theme.palette.mode === 'dark' ? '#1e2756' : 'grey.100',
                              borderColor: 'primary.light',
                              transform: 'translateY(-1px)',
                              boxShadow: '0 2px 8px rgba(0,0,0,0.08)'
                            }
                          }}
                        >
                          <Box sx={{ display: 'flex', gap: 1.5 }}>
                            <Avatar 
                              src={comment.user_avatar || '/default-avatar.png'} 
                              alt={comment.user_name}
                              sx={{
                                width: 40,
                                height: 40,
                                border: '2px solid',
                                borderColor: 'primary.light'
                              }}
                            />
                            <Box sx={{ flex: 1, minWidth: 0 }}>
                              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.5 }}>
                                <Typography 
                                  variant="subtitle2" 
                                  fontWeight={600}
                                  color="primary.main"
                                  sx={{ fontSize: '0.9rem' }}
                                >
                                  {comment.user_name}
                                </Typography>
                                <Typography 
                                  variant="caption" 
                                  color="text.secondary"
                                  sx={{
                                    bgcolor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.100',
                                    px: 0.8,
                                    py: 0.3,
                                    borderRadius: 1,
                                    fontSize: '0.7rem'
                                  }}
                                >
                                  {formatCommentDate(comment.created_at)}
                                </Typography>
                              </Box>
                              <Typography 
                                variant="body2" 
                                sx={{ 
                                  mb: 1,
                                  lineHeight: 1.5,
                                  color: 'text.primary',
                                  fontSize: '0.875rem'
                                }}
                              >
                                {comment.comment_text}
                              </Typography>
                              <Box sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
                                <Button 
                                  size="small" 
                                  onClick={() => handleReplyClick(comment.id)}
                                  startIcon={<CommentIcon sx={{ fontSize: 14 }} />}
                                  sx={{ 
                                    textTransform: 'none', 
                                    fontSize: '0.75rem',
                                    fontWeight: 500,
                                    color: 'primary.main',
                                    minHeight: 'auto',
                                    py: 0.5,
                                    px: 1,
                                    '&:hover': {
                                      bgcolor: 'primary.light',
                                      color: theme.palette.mode === 'dark' ? 'white' : 'white'
                                    }
                                  }}
                                >
                                  {t('docid_page.comments.reply')}
                                </Button>
                                
                                {/* Replies Toggle Button */}
                                {comment.replies && comment.replies.length > 0 && (
                                  <Button
                                    size="small"
                                    onClick={() => toggleRepliesExpansion(comment.id)}
                                    sx={{
                                      textTransform: 'none',
                                      fontSize: '0.75rem',
                                      fontWeight: 500,
                                      color: 'text.secondary',
                                      minHeight: 'auto',
                                      py: 0.5,
                                      px: 1,
                                      '&:hover': {
                                        bgcolor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.200',
                                        color: 'text.primary'
                                      }
                                    }}
                                  >
                                    {expandedReplies.has(comment.id) 
                                      ? t('docid_page.comments.hide_replies', { count: comment.replies.length, type: comment.replies.length === 1 ? t('docid_page.comments.reply_singular') : t('docid_page.comments.reply_plural') })
                                      : t('docid_page.comments.view_replies', { count: comment.replies.length, type: comment.replies.length === 1 ? t('docid_page.comments.reply_singular') : t('docid_page.comments.reply_plural') })
                                    }
                                  </Button>
                                )}
                              </Box>
                            </Box>
                          </Box>
                        </Box>

                        {/* Reply Input */}
                        {replyingTo === comment.id && (
                          <Box 
                            sx={{ 
                              ml: 5.5, 
                              mr: 1, 
                              mb: 2,
                              p: 1.5,
                              borderRadius: 2,
                              bgcolor: theme.palette.mode === 'dark' ? 'primary.dark' : 'primary.light',
                              border: '1px solid',
                              borderColor: 'primary.main'
                            }}
                          >
                                <TextField
                                  placeholder={t('docid_page.comments.reply_to', { name: comment.user_name })}
                                  fullWidth
                                  size="small"
                                  multiline
                                  minRows={2}
                                  value={replyText}
                                  onChange={(e) => setReplyText(e.target.value)}
                              sx={{ 
                                mb: 1.5,
                                '& .MuiOutlinedInput-root': {
                                  bgcolor: 'background.paper',
                                  borderRadius: 1.5,
                                  fontSize: '0.875rem',
                                  '&:hover .MuiOutlinedInput-notchedOutline': {
                                    borderColor: 'primary.main',
                                  },
                                  '& .MuiOutlinedInput-input': {
                                    color: 'text.primary'
                                  }
                                }
                              }}
                            />
                            <Box sx={{ display: 'flex', gap: 1, justifyContent: 'flex-end' }}>
                                  <Button
                                    size="small"
                                    onClick={handleCancelReply}
                                    sx={{
                                      textTransform: 'none',
                                      fontSize: '0.75rem',
                                      color: 'text.secondary',
                                      '&:hover': {
                                        bgcolor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.200'
                                      }
                                    }}
                                  >
                                    {t('docid_page.comments.cancel')}
                                  </Button>
                              <Button
                                variant="contained"
                                size="small"
                                onClick={() => handleReplySubmit(comment.id)}
                                disabled={commentLoading || !replyText.trim()}
                                sx={{
                                  textTransform: 'none',
                                  fontSize: '0.75rem',
                                  fontWeight: 600,
                                  px: 2,
                                  borderRadius: 1.5,
                                  bgcolor: 'primary.main',
                                  '&:hover': {
                                    bgcolor: 'primary.dark'
                                  }
                                }}
                                  >
                                    {commentLoading ? <CircularProgress size={14} color="inherit" /> : t('docid_page.comments.reply')}
                                  </Button>
                            </Box>
                          </Box>
                        )}

                        {/* Replies - Only show when expanded */}
                        {comment.replies && comment.replies.length > 0 && expandedReplies.has(comment.id) && (
                          <Box sx={{ ml: 5.5, mb: 1 }}>
                            {comment.replies.map((reply, replyIndex) => (
                              <Box
                                key={reply.id || replyIndex}
                                sx={{
                                  p: 1.5,
                                  mb: 1,
                                  borderRadius: 1.5,
                                  bgcolor: theme.palette.mode === 'dark' ? '#0d1b3a' : 'white',
                                  border: '1px solid',
                                  borderColor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.300',
                                  borderLeft: '3px solid',
                                  borderLeftColor: 'primary.light',
                                  transition: 'all 0.2s ease-in-out',
                                  '&:hover': {
                                    bgcolor: theme.palette.mode === 'dark' ? '#141a3a' : 'grey.50',
                                    borderLeftColor: 'primary.main',
                                    transform: 'translateX(2px)',
                                    boxShadow: '0 1px 4px rgba(0,0,0,0.05)'
                                  }
                                }}
                              >
                                <Box sx={{ display: 'flex', gap: 1 }}>
                                  <Avatar 
                                    src={reply.user_avatar || '/default-avatar.png'} 
                                    alt={reply.user_name}
                                    sx={{ 
                                      width: 28, 
                                      height: 28,
                                      border: '1px solid',
                                      borderColor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.300'
                                    }}
                                  />
                                  <Box sx={{ flex: 1, minWidth: 0 }}>
                                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.25 }}>
                                      <Typography 
                                        variant="caption" 
                                        fontWeight={600} 
                                        fontSize="0.8rem"
                                        color="primary.main"
                                      >
                                        {reply.user_name}
                                      </Typography>
                                      <Typography 
                                        variant="caption" 
                                        color="text.secondary"
                                        sx={{ fontSize: '0.65rem' }}
                                      >
                                        {formatCommentDate(reply.created_at)}
                                      </Typography>
                                    </Box>
                                    <Typography 
                                      variant="caption" 
                                      fontSize="0.8rem" 
                                      sx={{ 
                                        lineHeight: 1.4,
                                        color: 'text.primary',
                                        display: 'block'
                                      }}
                                    >
                                      {reply.comment_text}
                                    </Typography>
                                  </Box>
                                </Box>
                              </Box>
                            ))}
                          </Box>
                        )}
                      </Box>
                    ))}
                  </List>
                  
                  {/* Show More/Less Button for Parent Comments */}
                  {comments.length > 3 && (
                    <Box sx={{ textAlign: 'center', mt: 2, mb: 1 }}>
                      <Button
                        variant="outlined"
                        onClick={() => setShowAllComments(!showAllComments)}
                        sx={{ 
                          textTransform: 'none',
                          fontWeight: 600,
                          fontSize: '0.8rem',
                          px: 3,
                          py: 0.8,
                          borderRadius: 2,
                          borderWidth: 1.5,
                          borderColor: 'primary.main',
                          color: 'primary.main',
                          '&:hover': {
                            borderWidth: 1.5,
                            bgcolor: 'primary.light',
                            color: 'white',
                            transform: 'translateY(-1px)',
                            boxShadow: '0 2px 8px rgba(0,0,0,0.1)'
                          }
                        }}
                      >
                        {showAllComments 
                          ? t('docid_page.comments.show_less')
                          : t('docid_page.comments.show_all', { count: comments.length })
                        }
                      </Button>
                    </Box>
                  )}
                </Box>
              )}
                <Box sx={{ mt: 3, p: 2, borderRadius: 2, bgcolor: theme.palette.mode === 'dark' ? '#141a3a' : 'grey.50', border: '1px solid', borderColor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.200' }}>
                  {/* Error Message */}
                  {commentError && (
                    <Box sx={{ mb: 2, p: 1.5, borderRadius: 1, bgcolor: 'error.light', border: '1px solid', borderColor: 'error.main' }}>
                      <Typography variant="body2" color="error.dark" sx={{ fontWeight: 500 }}>
                        ⚠️ {commentError}
                      </Typography>
                    </Box>
                  )}
                  
                  {/* Success Message */}
                  {commentSuccess && (
                    <Box sx={{ mb: 2, p: 1.5, borderRadius: 1, bgcolor: 'success.light', border: '1px solid', borderColor: 'success.main' }}>
                      <Typography variant="body2" color="success.dark" sx={{ fontWeight: 500 }}>
                        ✅ {commentSuccess}
                      </Typography>
                    </Box>
                  )}
                  
                  <TextField
                    placeholder={t('docid_page.comments.placeholder')}
                    fullWidth
                    size="medium"
                    multiline
                    minRows={3}
                    value={comment}
                    onChange={e => setComment(e.target.value)}
                    sx={{ 
                      mb: 2,
                      '& .MuiOutlinedInput-root': {
                        bgcolor: 'background.paper',
                        borderRadius: 2,
                        fontSize: '0.95rem',
                        '&:hover .MuiOutlinedInput-notchedOutline': {
                          borderColor: 'primary.main',
                        },
                        '&.Mui-focused .MuiOutlinedInput-notchedOutline': {
                          borderColor: 'primary.main',
                          borderWidth: 2,
                        },
                        '& .MuiOutlinedInput-input': {
                          color: 'text.primary'
                        }
                      }
                    }}
                  />
                  <Box sx={{ display: 'flex', justifyContent: 'flex-end' }}>
                    <Button
                      variant="contained"
                      endIcon={commentLoading ? <CircularProgress size={20} color="inherit" /> : <SendIcon />}
                      size="medium"
                      sx={{ 
                        textTransform: 'none',
                        fontWeight: 600,
                        px: 4,
                        py: 1,
                        borderRadius: 2,
                        bgcolor: 'primary.main',
                        '&:hover': {
                          bgcolor: 'primary.dark',
                          transform: 'translateY(-1px)',
                          boxShadow: '0 4px 12px rgba(0,0,0,0.2)'
                        },
                        '&:disabled': {
                          bgcolor: theme.palette.mode === 'dark' ? '#2a3275' : 'grey.300'
                        }
                      }}
                      onClick={handleCommentSubmit}
                      disabled={commentLoading || !comment.trim()}
                      >
                        {commentLoading ? t('docid_page.comments.posting') : t('docid_page.comments.post_comment')}
                      </Button>
                  </Box>
                </Box>
            </Paper>
            {/* Related DOCiDs */}
            <Paper elevation={0} sx={{ p: 3, mb: 2, borderRadius: 2, boxShadow: '0 2px 8px rgba(0,0,0,0.05)', bgcolor: 'background.paper' }}>
              <Typography component="h2" fontWeight={600} mb={1.5} color="text.primary">
                {t('docid_page.sections.related_docids').trim()}
              </Typography>
              {relatedDocidsStatus === 'loading' ? (
                <Box sx={{ display: 'flex', justifyContent: 'center', py: 2 }}>
                  <CircularProgress size={20} />
                </Box>
              ) : relatedDocids.length === 0 ? (
                <Typography variant="body2" color="text.secondary">
                  {relatedDocidsStatus === 'unavailable'
                    ? t('docid_page.sections.related_docids_unavailable')
                    : t('docid_page.sections.related_docids_none')}
                </Typography>
              ) : (
                <Stack spacing={2}>
                  {relatedDocids.map((related) => {
                    const typeKey = RELATED_TYPE_KEYS[(related.resource_type || '').trim().toLowerCase()];
                    const typeLabel = typeKey
                      ? t(`docid_page.sections.related_types.${typeKey}`)
                      : related.resource_type;
                    const sharedAuthors = Array.isArray(related.shared_authors) ? related.shared_authors : [];
                    const sharedAuthorChip = sharedAuthors.length > 0 && (
                      <Chip
                        size="small"
                        variant="outlined"
                        label={sharedAuthors.length > 1
                          ? t('docid_page.sections.related_shares_authors', { name: sharedAuthors[0], others: sharedAuthors.length - 1 })
                          : t('docid_page.sections.related_shares_author', { name: sharedAuthors[0] })}
                        sx={RELATED_CHIP_SX}
                      />
                    );
                    return (
                      <Box key={related.id}>
                        <Link
                          href={`/docid/${formatDocIdForUrl(related.document_docid)}`}
                          underline="hover"
                          sx={{ fontWeight: 500, fontSize: '0.95rem', lineHeight: 1.4, display: 'block' }}
                        >
                          {related.document_title}
                        </Link>
                        <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75, mt: 0.75 }}>
                          {typeLabel && <Chip size="small" label={typeLabel} sx={RELATED_CHIP_SX} />}
                          {sharedAuthors.length > 1 ? (
                            <Tooltip title={sharedAuthors.join(', ')}>{sharedAuthorChip}</Tooltip>
                          ) : sharedAuthorChip}
                          {sharedAuthors.length === 0 && related.owner && (
                            <Chip
                              size="small"
                              variant="outlined"
                              icon={<PersonOutline />}
                              label={related.owner}
                              sx={RELATED_CHIP_SX}
                            />
                          )}
                        </Box>
                      </Box>
                    );
                  })}
                </Stack>
              )}
            </Paper>
          </Grid>
        </Grid>
      </Container>
    </Box>
  );
};

export default DocIDPage; 