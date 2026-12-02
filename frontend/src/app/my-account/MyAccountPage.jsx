"use client";

import React, { useEffect, useState, useMemo, useCallback, useRef } from 'react';
import {
  Box,
  Container,
  Typography,
  Grid,
  Paper,
  Avatar,
  Button,
  Accordion,
  AccordionSummary,
  AccordionDetails,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  IconButton,
  Pagination,
  useTheme,
  alpha,
  Chip,
  Modal,
  TextField,
  Select,
  MenuItem,
  FormControl,
  InputLabel,
  CircularProgress,
  Badge,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogContentText,
  DialogActions,
} from '@mui/material';
import {
  Description as DescriptionIcon,
  Lock as LockIcon,
  Folder as FolderIcon,
  Star as StarIcon,
  Add as AddIcon,
  ExpandMore as ExpandMoreIcon,
  Edit as EditIcon,
  ContentCopy as ContentCopyIcon,
  Visibility as VisibilityIcon,
  Delete as DeleteIcon,
  VerifiedUser as VerifiedUserIcon,
  Close as CloseIcon,
  PhotoCamera as PhotoCameraIcon,
} from '@mui/icons-material';
import { useSelector, useDispatch } from 'react-redux';
import { useRouter } from 'next/navigation';
import { allCountries, faculties } from '@/data/locationData';
import { useTranslation } from 'react-i18next';
import axios from 'axios'; // Added axios import
import { updateUserProfile } from '@/redux/slices/authSlice';
import { useToast } from '@/context/ToastContext';
import { mapOrcidRecord } from '@/lib/orcidProfile';
import OrcidProfileSection, { OrcidBadge } from './components/OrcidProfileSection';
import { loadProfileExtras, saveProfileExtras } from './profileExtrasStore';

const MyAccountPage = () => {
  const router = useRouter();
  const dispatch = useDispatch();
  const { t } = useTranslation();
  const { showToast } = useToast();
  const { user, isAuthenticated } = useSelector((state) => state.auth);
  const [expanded, setExpanded] = useState(false);
  const theme = useTheme();
  const [openEditModal, setOpenEditModal] = useState(false);
  const [accountTypeConfirmOpen, setAccountTypeConfirmOpen] = useState(false);
  const [loadingOrcid, setLoadingOrcid] = useState(false);
  const [orcidData, setOrcidData] = useState(null);
  const [orcidError, setOrcidError] = useState(null);
  const [orcidProfile, setOrcidProfile] = useState(null); // normalized ORCID data (source of truth)
  const [orcidSyncedAt, setOrcidSyncedAt] = useState(null);
  const [profileExtras, setProfileExtras] = useState({}); // user-entered values ORCID doesn't provide
  const orcidSyncRef = useRef(null);
  const [userPublications, setUserPublications] = useState([]);
  const [publicationsLoading, setPublicationsLoading] = useState(false);
  const [userStatistics, setUserStatistics] = useState(null);
  const [profileData, setProfileData] = useState(null);
  const [uploadingAvatar, setUploadingAvatar] = useState(false);
  const avatarInputRef = useRef(null);
  const [confirmRemoveAvatar, setConfirmRemoveAvatar] = useState(false);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [publicationToDelete, setPublicationToDelete] = useState(null);
  const [userDrafts, setUserDrafts] = useState([]);
  const [draftsLoading, setDraftsLoading] = useState(false);
  const [deleteDraftConfirmOpen, setDeleteDraftConfirmOpen] = useState(false);
  const [draftToDelete, setDraftToDelete] = useState(null);
  const [publicationsPage, setPublicationsPage] = useState(1);
  const [draftsPage, setDraftsPage] = useState(1);
  const itemsPerPage = 5;
  const [userAccountType, setUserAccountType] = useState('');
  const [accountTypesList, setAccountTypesList] = useState([]);
  const [editFormData, setEditFormData] = useState({
    fullName: user?.name || '',
    email: user?.email || '',
    format: '',
    faculty: '',
    role: '',
    country: '',
    city: '',
    location: '',
    orcid_id: '',
    ror_id: '',
    linkedin_profile_link: '',
    facebook_profile_link: '',
    x_profile_link: '',
    instagram_profile_link: '',
    github_profile_link: '',
    accountTypeId: '',
    profileImage: null
  });

  // Function to extract ORCID ID from email
  const extractOrcidFromEmail = (email) => {
    if (!email) return null;
    
    // Check if email ends with @orcid.org and extract the ORCID ID part
    const orcidPattern = /^(\d{4}-\d{4}-\d{4}-\d{3}[\dX])@orcid\.org$/i;
    const match = email.match(orcidPattern);
    
    return match ? match[1] : null;
  };

  // Function to get ORCID ID from various sources
  const getOrcidId = () => {
    const storedUser = localStorage.getItem('user');
    if (storedUser) {
      const userData = JSON.parse(storedUser);
      
      // First try to get direct ORCID ID
      if (userData.orcid) {
        return userData.orcid;
      }
      
      // If no direct ORCID ID, try to extract from email
      if (userData.email) {
        const extractedOrcid = extractOrcidFromEmail(userData.email);
        if (extractedOrcid) {
          return extractedOrcid;
        }
      }
    }
    
    // Also try from Redux user state
    if (user?.orcid) {
      return user.orcid;
    }
    
    if (user?.email) {
      const extractedOrcid = extractOrcidFromEmail(user.email);
      if (extractedOrcid) {
        return extractedOrcid;
      }
    }
    
    return null;
  };

  const displayValue = (value) => {
    if (value === null || value === undefined || String(value).trim() === '') {
      return t('my_account.common.n_a');
    }
    return value;
  };

  const formatLocation = (profile) => {
    if (profile?.location) return profile.location;
    const parts = [profile?.city, profile?.country].filter(Boolean);
    return parts.length ? parts.join(', ') : '';
  };

  const mapProfileToForm = (profile) => ({
    fullName: profile?.full_name || user?.name || '',
    email: profile?.email || user?.email || '',
    format: '',
    faculty: profile?.affiliation || '',
    role: profile?.role && !['user', 'admin', 'pid_minter'].includes(String(profile.role).toLowerCase())
      ? profile.role
      : '',
    country: profile?.country || '',
    city: profile?.city || '',
    location: profile?.location || '',
    orcid_id: profile?.orcid_id || '',
    ror_id: profile?.ror_id || '',
    linkedin_profile_link: profile?.linkedin_profile_link || '',
    facebook_profile_link: profile?.facebook_profile_link || '',
    x_profile_link: profile?.x_profile_link || '',
    instagram_profile_link: profile?.instagram_profile_link || '',
    github_profile_link: profile?.github_profile_link || '',
    accountTypeId: profile?.account_type_id ?? '',
    profileImage: null
  });

  const persistLocalUser = (userData) => {
    if (typeof window === 'undefined' || !userData) return;
    try {
      const storedUser = JSON.parse(localStorage.getItem('user') || '{}');
      localStorage.setItem('user', JSON.stringify({
        ...storedUser,
        full_name: userData.full_name ?? storedUser.full_name,
        email: userData.email ?? storedUser.email,
        avator: userData.avator !== undefined ? userData.avator : storedUser.avator,
        affiliation: userData.affiliation ?? storedUser.affiliation,
        account_type_name: userData.account_type_name !== undefined
          ? userData.account_type_name
          : storedUser.account_type_name,
        account_type_id: userData.account_type_id !== undefined
          ? userData.account_type_id
          : storedUser.account_type_id,
      }));
    } catch (error) {
      console.warn('Failed to persist local user profile:', error);
    }
  };

  const applyUpdatedUser = (userData) => {
    if (!userData) return;
    setProfileData((prev) => ({ ...(prev || {}), ...userData }));
    dispatch(updateUserProfile(userData));
    persistLocalUser(userData);
    if (userData.account_type_name !== undefined) {
      setUserAccountType(userData.account_type_name || '');
    }
  };

  const fetchUserProfile = async () => {
    if (!user?.id) return;
    try {
      const response = await axios.get(`/api/user-profile/${user.id}`);
      const profile = response.data;
      setProfileData(profile);
      setEditFormData(mapProfileToForm(profile));
      if (profile?.account_type_name) {
        setUserAccountType(profile.account_type_name);
      }
    } catch (error) {
      console.error('Error fetching user profile:', error);
    }
  };

  const uploadAvatarFile = async (file) => {
    if (!user?.id || !file) return null;
    const formData = new FormData();
    formData.append('avatar', file);
    const response = await axios.put(`/api/user-profile/${user.id}`, formData);
    const userData = response.data?.user_data;
    if (userData) {
      applyUpdatedUser(userData);
    }
    return userData;
  };

  const handleEditModalOpen = () => {
    setEditFormData(mapProfileToForm(profileData));
    setOpenEditModal(true);
  };
  const handleEditModalClose = () => setOpenEditModal(false);

  const handleEditFormChange = (event) => {
    const { name, value } = event.target;
    setEditFormData(prev => ({
      ...prev,
      [name]: value
    }));
  };

  const handleFileChange = (event) => {
    const file = event.target.files[0];
    setEditFormData(prev => ({
      ...prev,
      profileImage: file
    }));
  };

  const handleCardAvatarChange = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;

    try {
      setUploadingAvatar(true);
      await uploadAvatarFile(file);
    } catch (error) {
      console.error('Error uploading avatar:', error);
      showToast(error.response?.data?.error || error.response?.data?.message || 'Failed to update profile picture. Please try again.', 'error');
    } finally {
      setUploadingAvatar(false);
    }
  };

  const handleAvatarInputClick = () => {
    if (!uploadingAvatar) {
      avatarInputRef.current?.click();
    }
  };

  const currentAvatarSrc = profileData?.avator || user?.picture || '/default-avatar.png';
  // Only offer "Remove photo" for a photo the user uploaded, not the built-in default.
  const hasCustomAvatar = Boolean(profileData?.avator) && !String(profileData.avator).includes('default-avatar');

  const handleRemoveAvatar = async () => {
    if (!user?.id) return;
    setConfirmRemoveAvatar(false);
    try {
      setUploadingAvatar(true);
      // The profile update accepts "avator"; an empty value clears the photo.
      const response = await axios.put(`/api/user-profile/${user.id}`, { avator: '' });
      applyUpdatedUser(response.data?.user_data || { avator: '' });
      showToast(t('my_account.photo_removed', 'Profile photo removed'), 'success');
    } catch (error) {
      console.error('Error removing avatar:', error);
      showToast(error.response?.data?.error || error.response?.data?.message || 'Failed to remove profile picture. Please try again.', 'error');
    } finally {
      setUploadingAvatar(false);
    }
  };

  const handleUpdateProfile = async (e) => {
    // Prevent default form submission if event is passed
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }

    if (!user?.id) return;

    try {
      const updatePayload = {
        full_name: editFormData.fullName,
        email: editFormData.email,
        affiliation: editFormData.faculty,
        role: editFormData.role,
        country: editFormData.country,
        city: editFormData.city,
        location: editFormData.location,
        orcid_id: editFormData.orcid_id,
        ror_id: editFormData.ror_id,
        linkedin_profile_link: editFormData.linkedin_profile_link,
        facebook_profile_link: editFormData.facebook_profile_link,
        x_profile_link: editFormData.x_profile_link,
        instagram_profile_link: editFormData.instagram_profile_link,
        github_profile_link: editFormData.github_profile_link,
        ...(editFormData.accountTypeId !== '' && editFormData.accountTypeId !== null
          ? { account_type_id: Number(editFormData.accountTypeId) }
          : {}),
      };

      const response = await axios.put(
        `/api/user-profile/${user.id}`,
        updatePayload
      );

      let updatedUser = response.data.user_data || {};

      if (editFormData.profileImage instanceof File) {
        try {
          const avatarUser = await uploadAvatarFile(editFormData.profileImage);
          if (avatarUser) {
            updatedUser = { ...updatedUser, ...avatarUser };
          }
        } catch (avatarError) {
          console.error('Error uploading avatar:', avatarError);
          applyUpdatedUser(updatedUser);
          setEditFormData(mapProfileToForm({ ...(profileData || {}), ...updatedUser }));
          handleEditModalClose();
          showToast(avatarError.response?.data?.error || 'Profile details saved, but the photo could not be uploaded.', 'warning');
          return;
        }
      }

      applyUpdatedUser(updatedUser);
      setEditFormData(mapProfileToForm({ ...(profileData || {}), ...updatedUser }));
      fetchUserStatistics();
      handleEditModalClose();
      showToast('Profile updated successfully!', 'success');
    } catch (error) {
      console.error('Error updating profile:', error);
      showToast(error.response?.data?.error || 'Failed to update profile. Please try again.', 'error');
    }
  };

  // Function to fetch user's publications using new API endpoint
  const fetchUserPublications = async () => {
    if (!user?.id) return;

    try {
      setPublicationsLoading(true);

      // Use the new user-profile publications endpoint
      const response = await axios.get(`/api/user-profile/${user.id}/publications`, {
        params: {
          page: 1,
          page_size: 10,
          sort: 'published',
          order: 'desc'
        }
      });

      // The new API returns publications directly
      setUserPublications(response.data.publications || []);

      console.log('User publications:', response.data);
    } catch (error) {
      console.error('Error fetching user publications:', error);

      // Fallback to old API if new one fails
      try {
        const fallbackResponse = await axios.get('/api/publications/get-publications');
        const userPubs = fallbackResponse.data.data.filter(pub => pub.user_id === user.id);
        setUserPublications(userPubs);
      } catch (fallbackError) {
        console.error('Fallback also failed:', fallbackError);
        setUserPublications([]);
      }
    } finally {
      setPublicationsLoading(false);
    }
  };

  // Function to fetch user's drafts
  const fetchUserDrafts = async () => {
    if (!user?.id) return;

    try {
      setDraftsLoading(true);
      const response = await axios.get(`/api/publications/draft/by-user/${user.id}`);

      if (response.data.hasDrafts && response.data.drafts) {
        setUserDrafts(response.data.drafts);
      } else {
        setUserDrafts([]);
      }
    } catch (error) {
      console.error('Error fetching user drafts:', error);
      setUserDrafts([]);
    } finally {
      setDraftsLoading(false);
    }
  };

  // Function to fetch ORCID data
  const fetchOrcidData = async (orcidId, accessToken) => {
    if (!orcidId) {
      console.log('No ORCID ID provided, skipping ORCID data fetch');
      return;
    }
    
    console.log('Attempting to fetch ORCID data for:', orcidId);
    console.log('Access token available:', !!accessToken);
    
    setLoadingOrcid(true);
    setOrcidError(null);
    try {
      const apiUrl = `/api/orcid?orcidId=${orcidId}&accessToken=${accessToken || ''}`;
      console.log('Fetching from:', apiUrl);
      
      const response = await fetch(apiUrl);
      
      console.log('ORCID API response status:', response.status);
      console.log('ORCID API response headers:', Object.fromEntries(response.headers.entries()));
      
      if (!response.ok) {
        const errorText = await response.text();
        console.error('ORCID API error response:', errorText);
        throw new Error(`Failed to fetch ORCID data: ${response.status} ${response.statusText}`);
      }

      const data = await response.json();
      console.log('ORCID data received:', data);
      setOrcidData(data);
      
      // Update form data with ORCID information (with safe access)
      if (data.name) {
        setEditFormData(prev => ({
          ...prev,
          fullName: (data.name['given-names']?.value || '') + ' ' + (data.name['family-name']?.value || ''),
          faculty: data.employments?.['employment-summary']?.[0]?.department || '',
          country: data.addresses?.['address']?.[0]?.country || ''
        }));
      }

    } catch (error) {
      console.error('Error fetching ORCID data:', error);
      console.error('Error details:', error.message);
      
      // Check if it's a network error or API not found
      if (error.message.includes('404')) {
        setOrcidError('ORCID API endpoint not available. ORCID features disabled.');
        console.warn('ORCID API endpoint not found - continuing without ORCID data');
      } else if (error.message.includes('Failed to fetch')) {
        setOrcidError('Network error while fetching ORCID data.');
        console.warn('Network error fetching ORCID data - continuing without ORCID data');
      } else {
        setOrcidError('Failed to fetch ORCID data. ORCID features may be limited.');
      }
    } finally {
      setLoadingOrcid(false);
    }
  };

  useEffect(() => {
    const fetchAccountTypes = async () => {
      try {
        const response = await axios.get('/api/auth/get-list-account-types');
        setAccountTypesList(Array.isArray(response.data) ? response.data : []);
      } catch (error) {
        console.error('Error fetching account types:', error);
      }
    };

    fetchAccountTypes();
  }, []);

  // Fetch account type from localStorage and ORCID data when component mounts
  useEffect(() => {
    // Extract account_type_name from localStorage
   try {
    const storedUser = localStorage.getItem('user');
    console.log('Raw user:', storedUser);

    if (storedUser) {
      const parsedUser = JSON.parse(storedUser);
      console.log('Parsed user:', parsedUser);

      const accountTypeName = parsedUser?.account_type_name || '';
      console.log('account_type_name:', accountTypeName);

      setUserAccountType(accountTypeName);
    }
  } catch (error) {
    console.error('Error parsing user data:', error);
  }

    // ORCID data is loaded by the ORCID sync effect (see syncFromOrcid)
  }, []);

  // Function to fetch user statistics
  const fetchUserStatistics = async () => {
    if (!user?.id) return;

    try {
      const response = await axios.get(`/api/user-profile/${user.id}/statistics`);
      setUserStatistics(response.data);
      console.log('User statistics:', response.data);
    } catch (error) {
      console.error('Error fetching user statistics:', error);
    }
  };

  // Fetch user publications, drafts, and statistics when user is available
  useEffect(() => {
    if (user?.id) {
      fetchUserProfile();
      fetchUserPublications();
      fetchUserDrafts();
      fetchUserStatistics();
    }
  }, [user?.id]);

  // ---------------- ORCID -> DOCiD sync (ORCID is the primary source of truth) ----------------
  const ORCID_SYNCED_BASIC_FIELDS = ['full_name', 'affiliation', 'role', 'country', 'orcid_id'];

  const orcidLocks = useMemo(() => {
    const b = orcidProfile?.basic || {};
    return {
      fullName: !!b.full_name,
      faculty: !!b.affiliation,
      role: !!b.role,
      country: !!b.country,
      orcid_id: !!b.orcid_id,
    };
  }, [orcidProfile]);

  const syncFromOrcid = useCallback(async ({ force = false, silent = true } = {}) => {
    if (!user?.id) return;
    const orcidId = (profileData?.orcid_id || getOrcidId() || '').trim();
    if (!orcidId) return;
    if (!force && orcidSyncRef.current === orcidId) return;
    orcidSyncRef.current = orcidId;

    setLoadingOrcid(true);
    setOrcidError(null);
    try {
      const res = await axios.get(`/api/orcid/record/${encodeURIComponent(orcidId)}`);
      const mapped = mapOrcidRecord(res.data?.record, res.data?.orcid_id || orcidId);
      setOrcidProfile(mapped);
      setOrcidSyncedAt(new Date());

      // Push ORCID values into the DOCiD profile where they differ (ORCID wins)
      const current = profileData || {};
      const updates = {};
      ORCID_SYNCED_BASIC_FIELDS.forEach((field) => {
        const orcidVal = mapped?.basic?.[field];
        if (orcidVal && String(orcidVal).trim() !== String(current[field] || '').trim()) {
          updates[field] = orcidVal;
        }
      });

      if (Object.keys(updates).length > 0) {
        const putRes = await axios.put(`/api/user-profile/${user.id}`, updates);
        const updatedUser = putRes.data?.user_data || updates;
        applyUpdatedUser(updatedUser);
        setEditFormData(mapProfileToForm({ ...current, ...updatedUser }));
        if (!silent) showToast('Profile synchronized from ORCID.', 'success');
      } else if (!silent) {
        showToast('Profile is already up to date with ORCID.', 'info');
      }
    } catch (error) {
      console.error('ORCID sync failed:', error);
      setOrcidError('Could not load your ORCID record. Showing DOCiD data.');
      if (!silent) showToast('Could not reach ORCID. Please try again later.', 'error');
    } finally {
      setLoadingOrcid(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user?.id, profileData]);

  // Sync automatically once the DOCiD profile has loaded
  useEffect(() => {
    if (profileData) syncFromOrcid();
  }, [profileData, syncFromOrcid]);

  // Keep ORCID data in sync automatically: every 5 minutes and whenever the tab regains focus
  useEffect(() => {
    if (!profileData?.orcid_id && !getOrcidId()) return;
    const resync = () => { if (document.visibilityState === 'visible') syncFromOrcid({ force: true }); };
    const interval = setInterval(resync, 5 * 60 * 1000);
    document.addEventListener('visibilitychange', resync);
    return () => { clearInterval(interval); document.removeEventListener('visibilitychange', resync); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [syncFromOrcid]);

  // Load user-entered values for fields ORCID doesn't provide
  useEffect(() => {
    if (!user?.id) return;
    loadProfileExtras(user.id).then((extras) => setProfileExtras(extras || {}));
  }, [user?.id]);

  const saveExtras = async (patch) => {
    const next = { ...profileExtras, ...patch };
    await saveProfileExtras(user?.id, next);
    setProfileExtras(next);
    showToast('Profile updated successfully!', 'success');
  };

  const workItems = (works) => (works || []).map((w) => ({
    text: [w.title, w.journal, w.year].filter(Boolean).join(' · '),
    url: w.url || undefined,
  }));

  // Redirect if not authenticated (only once on mount)
  useEffect(() => {
    if (!isAuthenticated) {
      router.push('/login');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isAuthenticated]);

  const categories = [
    { title: t('my_account.categories.total_docids'), count: userStatistics?.total_publications || user?.total_docids || 0, icon: DescriptionIcon },
    { title: t('my_account.categories.indigenous_knowledge'), count: user?.indigenous_knowledge_count || 0, icon: FolderIcon },
    { title: t('my_account.categories.panfest'), count: user?.panfest_count || 0, icon: FolderIcon },
    { title: t('my_account.categories.cultural_heritage'), count: user?.cultural_heritage_count || 0, icon: FolderIcon },
    { title: t('my_account.categories.project'), count: user?.project_count || 0, icon: FolderIcon },
    { title: t('my_account.categories.funder'), count: user?.funder_count || 0, icon: FolderIcon },
    { title: t('my_account.categories.dmp'), count: user?.dmp_count || 0, icon: FolderIcon },
    { title: t('my_account.categories.favorite_docids'), count: user?.favorite_docids_count || 0, icon: StarIcon },
  ];

  // Update basicInfoFields from saved profile data
  const basicInfoFields = [
    { 
      label: t('my_account.fields.full_name'), 
      fromOrcid: !!orcidProfile?.basic?.full_name,
      value: displayValue(profileData?.full_name || user?.name),
      loading: false
    },
    { 
      label: t('my_account.fields.email'), 
      value: displayValue(profileData?.email || user?.email),
      loading: false 
    },
    {
      label: 'Account Type',
      value: displayValue(
        profileData?.account_type_name ||
        (userAccountType === 'Individual' ? 'Individual' : userAccountType === 'Institutional' ? 'Institutional' : userAccountType)
      ),
      loading: false
    },
    {
      label: t('my_account.fields.affiliation'),
      fromOrcid: !!orcidProfile?.basic?.affiliation,
      value: displayValue(profileData?.affiliation || user?.affiliation),
      loading: false
    },
    { 
      label: t('my_account.fields.role'), 
      fromOrcid: !!orcidProfile?.basic?.role,
      value: displayValue(
        profileData?.role && !['user', 'admin', 'pid_minter'].includes(String(profileData.role).toLowerCase())
          ? profileData.role
          : ''
      ),
      loading: false
    },
    { 
      label: t('my_account.fields.orcid_id'), 
      fromOrcid: !!orcidProfile?.basic?.orcid_id,
      value: displayValue(profileData?.orcid_id || getOrcidId()),
      loading: false
    },
    { 
      label: t('my_account.fields.ror_id'), 
      value: displayValue(profileData?.ror_id),
      loading: false
    },
    { 
      label: t('my_account.fields.location'), 
      fromOrcid: !!orcidProfile?.basic?.country,
      value: displayValue(formatLocation(profileData)),
      loading: false
    },
  ];

  // Update professionalFields with ORCID data
  const professionalFields = [
    { 
      label: t('my_account.fields.research_field'), 
      value: t('my_account.common.no_data_available')
    },
    { 
      label: t('my_account.fields.years_experience'), 
      value: t('my_account.common.no_data_available')
    },
    { 
      label: t('my_account.fields.languages'), 
      value: t('my_account.common.no_data_available')
    },
  ];

  const researchFields = [
    { 
      label: t('my_account.fields.active_projects'), 
      value: user?.active_projects || ''
    },
    { 
      label: t('my_account.fields.data_management_plan'), 
      value: user?.data_management_plan || ''
    },
    { 
      label: t('my_account.fields.pid_for_projects'), 
      value: user?.pid_for_projects || ''
    },
  ];

  // Update publicationFields with ORCID data
  const publicationFields = [
    { 
      label: t('my_account.fields.recent_publications'), 
      value: t('my_account.common.no_data_available')
    },
    { 
      label: t('my_account.fields.preprints'), 
      value: t('my_account.common.no_data_available')
    },
    { 
      label: t('my_account.fields.other_research_outputs'), 
      value: t('my_account.common.no_data_available')
    },
  ];

  // Update fundingFields with ORCID data
  const fundingFields = [
    { 
      label: t('my_account.fields.funder_information'), 
      value: t('my_account.common.no_data_available')
    },
    { 
      label: t('my_account.fields.grants'), 
      value: t('my_account.common.no_data_available')
    },
  ];

  // Update collaborationFields with ORCID data
  const collaborationFields = [
    { 
      label: t('my_account.fields.coauthors_collaborators'), 
      value: t('my_account.common.no_data_available')
    },
    { 
      label: t('my_account.fields.institutional_affiliations'), 
      value: t('my_account.common.no_data_available')
    },
  ];

  // Update externalIdentifierFields with ORCID data
  const externalIdentifierFields = [
    { 
      label: t('my_account.fields.orcid'), 
      value: t('my_account.common.no_data_available')
    },
    { 
      label: t('my_account.fields.researcher_id'), 
      value: t('my_account.common.no_data_available')
    },
    { 
      label: t('my_account.fields.scopus_author_id'), 
      value: t('my_account.common.no_data_available')
    },
    { 
      label: t('my_account.fields.google_scholar_profile'), 
      value: t('my_account.common.no_data_available')
    },
  ];

  // Update licensingFields with ORCID data
  const licensingFields = [
    { 
      label: t('my_account.fields.preferred_licensing'), 
      value: t('my_account.common.no_data_available')
    },
    { 
      label: t('my_account.fields.data_sharing_preferences'), 
      value: t('my_account.common.no_data_available')
    },
  ];

  // Update contactFields with ORCID data
  const contactFields = [
    { 
      label: t('my_account.fields.primary_contact'), 
      value: t('my_account.common.no_data_available')
    },
    { 
      label: t('my_account.fields.public_profile_link'), 
      value: t('my_account.common.no_data_available')
    },
  ];

  const handleAccordionChange = (panel) => (event, isExpanded) => {
    setExpanded(isExpanded ? panel : false);
  };

  // Handle delete publication
  const handleDeleteClick = (publication) => {
    setPublicationToDelete(publication);
    setDeleteConfirmOpen(true);
  };

  const handleDeleteConfirm = async () => {
    if (!publicationToDelete) return;

    try {
      // Try to delete using the publication ID
      const docid = publicationToDelete.document_docid || publicationToDelete.docid;

      // Get JWT token from user state or localStorage
      const accessToken = user?.accessToken;

      // Note: This assumes there's a delete endpoint - if not, we show a warning
      const response = await axios.delete(`/api/publications/${publicationToDelete.id}`, {
        headers: accessToken ? {
          'Authorization': `Bearer ${accessToken}`
        } : {}
      });

      if (response.status === 200) {
        // Retiring keeps the record; mark it retired in local state
        const retiredAt = response.data?.deleted_at || new Date().toISOString();
        setUserPublications(prev =>
          prev.map(pub => (pub.id === publicationToDelete.id ? { ...pub, deleted_at: retiredAt } : pub))
        );

        // Refetch statistics
        fetchUserStatistics();

        showToast('DOCiD retired successfully.', 'success');
      }
    } catch (error) {
      console.error('Error deleting publication:', error);

      // Get error message from response if available
      const errorMessage = error.response?.data?.error || error.message;

      // Show appropriate error message
      if (error.response?.status === 401) {
        showToast('Authentication required. Please log in again.', 'error');
      } else if (error.response?.status === 403) {
        showToast(errorMessage || 'You do not have permission to retire this DOCiD.', 'error');
      } else if (error.response?.status === 404) {
        showToast(errorMessage || 'Publication not found.', 'error');
      } else {
        showToast(errorMessage || 'Failed to retire DOCiD. Please try again.', 'error');
      }
    } finally {
      setDeleteConfirmOpen(false);
      setPublicationToDelete(null);
    }
  };

  const handleDeleteCancel = () => {
    setDeleteConfirmOpen(false);
    setPublicationToDelete(null);
  };

  // Handle delete draft
  const handleDeleteDraftClick = (draft) => {
    setDraftToDelete(draft);
    setDeleteDraftConfirmOpen(true);
  };

  const handleDeleteDraftConfirm = async () => {
    if (!draftToDelete || !user?.email) return;

    try {
      await axios.delete(`/api/publications/draft/${user.email}/${draftToDelete.resource_type_id}`);

      setUserDrafts(userDrafts.filter(d => d.id !== draftToDelete.id));
      showToast('Draft deleted successfully!', 'success');
    } catch (error) {
      console.error('Error deleting draft:', error);
      showToast('Failed to delete draft. Please try again.', 'error');
    } finally {
      setDeleteDraftConfirmOpen(false);
      setDraftToDelete(null);
    }
  };

  const handleDeleteDraftCancel = () => {
    setDeleteDraftConfirmOpen(false);
    setDraftToDelete(null);
  };

  const handleEditDraft = (draft) => {
    router.push(`/assign-docid?draft_resource_type=${draft.resource_type_id}`);
  };

  const accordionSections = [
    { 
      id: 'basic', 
      title: t('my_account.sections.basic_information'),
      content: (
        <Box sx={{ p: 2, backgroundColor: 'background.paper', borderRadius: 2 }}>
          <Box sx={{ 
            display: 'flex', 
            justifyContent: 'space-between', 
            alignItems: 'center',
            mb: 2
          }}>
            <Typography 
              variant="subtitle1" 
              sx={{ 
                color: 'primary.main',
                fontWeight: 500
              }}
            >
              {t('my_account.sections.basic_information')}
            </Typography>
            <Button 
              onClick={handleEditModalOpen}
              sx={{ 
                minWidth: 'auto', 
                p: 1,
                color: theme.palette.mode === 'dark' ? theme.palette.common.white : '#1565c0',
                '&:hover': {
                  backgroundColor: theme.palette.mode === 'dark' 
                    ? alpha(theme.palette.common.white, 0.1) 
                    : alpha('#1565c0', 0.1)
                }
              }}
            >
              <EditIcon fontSize="small" />
            </Button>
          </Box>
          {basicInfoFields.map((field, index) => (
            <Box 
              key={index} 
              sx={{ 
                display: 'flex',
                mb: index !== basicInfoFields.length - 1 ? 2 : 0
              }}
            >
              <Typography 
                sx={{ 
                  color: 'primary.main',
                  width: '120px',
                  flexShrink: 0
                }}
              >
                {field.label}
              </Typography>
              {field.loading ? (
                <CircularProgress size={20} sx={{ ml: 2 }} />
              ) : (
                <Box sx={{ display: 'flex', alignItems: 'center', minWidth: 0 }}>
                  <Typography sx={{ color: 'text.primary', wordBreak: 'break-word' }}>
                    {field.value}
                  </Typography>
                  {field.fromOrcid && <OrcidBadge />}
                </Box>
              )}
            </Box>
          ))}
          {(profileData?.orcid_id || orcidProfile) && (
            <Box sx={{ mt: 2, pt: 2, borderTop: 1, borderColor: 'divider', display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <Typography variant="caption" color={orcidError ? 'error' : 'text.secondary'} sx={{ flex: 1 }}>
                {loadingOrcid
                  ? 'Syncing with ORCID…'
                  : orcidError
                    ? orcidError
                    : orcidSyncedAt
                      ? `ORCID: Last synced ${orcidSyncedAt.toLocaleTimeString()}`
                      : ''}
              </Typography>
            </Box>
          )}
        </Box>
      )
    },
    {
      id: 'professional',
      title: t('my_account.sections.professional_background'),
      content: (
        <OrcidProfileSection
          title={t('my_account.sections.professional_background')}
          emptyText={t('my_account.common.no_data_available')}
          labelWidth={160}
          onSave={saveExtras}
          fields={[
            { key: 'professional_description', label: 'Biography:', orcidValue: orcidProfile?.biography, userValue: profileExtras.professional_description ?? user?.professional_description, multiline: true },
            { key: 'research_field', label: t('my_account.fields.research_field'), orcidValue: orcidProfile?.researchField, userValue: profileExtras.research_field },
            { key: 'years_experience', label: t('my_account.fields.years_experience'), orcidValue: orcidProfile?.yearsExperience, userValue: profileExtras.years_experience },
            { key: 'languages', label: t('my_account.fields.languages'), userValue: profileExtras.languages },
          ]}
        />
      ),
    },
    {
      id: 'research',
      title: t('my_account.sections.research_projects'),
      content: (
        <OrcidProfileSection
          title={t('my_account.sections.research_projects')}
          emptyText={t('my_account.common.no_data_available')}
          labelWidth={180}
          onSave={saveExtras}
          fields={[
            { key: 'active_projects', label: t('my_account.fields.active_projects'), userValue: profileExtras.active_projects ?? user?.active_projects, multiline: true },
            { key: 'data_management_plan', label: t('my_account.fields.data_management_plan'), userValue: profileExtras.data_management_plan ?? user?.data_management_plan },
            { key: 'pid_for_projects', label: t('my_account.fields.pid_for_projects'), userValue: profileExtras.pid_for_projects ?? user?.pid_for_projects },
          ]}
        />
      ),
    },
    {
      id: 'publications',
      title: t('my_account.sections.publications_outputs'),
      content: (
        <OrcidProfileSection
          title={t('my_account.sections.publications_outputs')}
          emptyText={t('my_account.common.no_data_available')}
          labelWidth={180}
          onSave={saveExtras}
          fields={[
            { key: 'recent_publications', label: t('my_account.fields.recent_publications'), orcidValue: workItems(orcidProfile?.recentPublications), userValue: profileExtras.recent_publications, multiline: true },
            { key: 'preprints', label: t('my_account.fields.preprints'), orcidValue: workItems(orcidProfile?.preprints), userValue: profileExtras.preprints, multiline: true },
            { key: 'other_research_outputs', label: t('my_account.fields.other_research_outputs'), orcidValue: workItems(orcidProfile?.otherOutputs), userValue: profileExtras.other_research_outputs, multiline: true },
          ]}
        />
      ),
    },
    {
      id: 'funding',
      title: t('my_account.sections.funding'),
      content: (
        <OrcidProfileSection
          title={t('my_account.sections.funding')}
          emptyText={t('my_account.common.no_data_available')}
          labelWidth={180}
          onSave={saveExtras}
          fields={[
            { key: 'funder_information', label: t('my_account.fields.funder_information'), orcidValue: (orcidProfile?.funders || []).join(', '), userValue: profileExtras.funder_information },
            { key: 'grants', label: t('my_account.fields.grants'), orcidValue: (orcidProfile?.grants || []).map((g) => ({ text: [g.title, g.funder, g.grantNumber && `#${g.grantNumber}`, g.startYear].filter(Boolean).join(' · ') })), userValue: profileExtras.grants, multiline: true },
          ]}
        />
      ),
    },
    {
      id: 'collaboration',
      title: t('my_account.sections.collaboration'),
      content: (
        <OrcidProfileSection
          title={t('my_account.sections.collaboration')}
          emptyText={t('my_account.common.no_data_available')}
          labelWidth={200}
          onSave={saveExtras}
          fields={[
            { key: 'coauthors_collaborators', label: t('my_account.fields.coauthors_collaborators'), userValue: profileExtras.coauthors_collaborators, multiline: true },
            { key: 'institutional_affiliations', label: t('my_account.fields.institutional_affiliations'), orcidValue: (orcidProfile?.institutionalAffiliations || []).join(', '), userValue: profileExtras.institutional_affiliations },
          ]}
        />
      ),
    },
    {
      id: 'external',
      title: t('my_account.sections.external_identifiers'),
      content: (
        <OrcidProfileSection
          title={t('my_account.sections.external_identifiers')}
          emptyText={t('my_account.common.no_data_available')}
          labelWidth={200}
          onSave={saveExtras}
          fields={[
            { key: 'orcid', label: t('my_account.fields.orcid'), orcidValue: orcidProfile ? { text: orcidProfile.orcidId, url: orcidProfile.orcidUrl } : '', userValue: profileData?.orcid_id },
            { key: 'researcher_id', label: t('my_account.fields.researcher_id'), orcidValue: orcidProfile?.researcherId ? { text: orcidProfile.researcherId.value, url: orcidProfile.researcherId.url } : '', userValue: profileExtras.researcher_id },
            { key: 'scopus_author_id', label: t('my_account.fields.scopus_author_id'), orcidValue: orcidProfile?.scopusId ? { text: orcidProfile.scopusId.value, url: orcidProfile.scopusId.url } : '', userValue: profileExtras.scopus_author_id },
            { key: 'google_scholar_profile', label: t('my_account.fields.google_scholar_profile'), orcidValue: orcidProfile?.googleScholar ? { text: orcidProfile.googleScholar.value, url: orcidProfile.googleScholar.url } : '', userValue: profileExtras.google_scholar_profile },
          ]}
        />
      ),
    },
    {
      id: 'licensing',
      title: t('my_account.sections.licensing_data_sharing'),
      content: (
        <OrcidProfileSection
          title={t('my_account.sections.licensing_data_sharing')}
          emptyText={t('my_account.common.no_data_available')}
          labelWidth={200}
          onSave={saveExtras}
          fields={[
            { key: 'preferred_licensing', label: t('my_account.fields.preferred_licensing'), userValue: profileExtras.preferred_licensing },
            { key: 'data_sharing_preferences', label: t('my_account.fields.data_sharing_preferences'), userValue: profileExtras.data_sharing_preferences, multiline: true },
          ]}
        />
      ),
    },
    {
      id: 'contact',
      title: t('my_account.sections.contact_information'),
      content: (
        <OrcidProfileSection
          title={t('my_account.sections.contact_information')}
          emptyText={t('my_account.common.no_data_available')}
          labelWidth={180}
          onSave={saveExtras}
          fields={[
            { key: 'primary_contact', label: t('my_account.fields.primary_contact'), orcidValue: orcidProfile?.primaryContact, userValue: profileExtras.primary_contact || profileData?.email },
            { key: 'public_profile_link', label: t('my_account.fields.public_profile_link'), orcidValue: orcidProfile?.publicProfileLink ? { url: orcidProfile.publicProfileLink } : '', userValue: profileExtras.public_profile_link },
          ]}
        />
      ),
    },
  ];

  const editFieldSx = {
    '& .MuiOutlinedInput-root': {
      backgroundColor: theme.palette.mode === 'dark' ? '#1a1a1a' : '#ffffff',
      '& input, & .MuiSelect-select': {
        color: theme.palette.mode === 'dark' ? '#ffffff' : '#000000',
      }
    },
    '& .MuiInputLabel-root': {
      color: theme.palette.mode === 'dark' ? '#aaaaaa' : '#666666',
    }
  };

  const currentAccountTypeId = profileData?.account_type_id ?? user?.account_type_id ?? null;
  const isAccountTypeChanged = editFormData.accountTypeId !== ''
    && editFormData.accountTypeId !== null
    && Number(editFormData.accountTypeId) !== Number(currentAccountTypeId);
  const accountTypeNameById = (accountTypeId) => accountTypesList.find(
    (accountType) => Number(accountType.id) === Number(accountTypeId)
  )?.account_type_name || t('my_account.basic_info.not_set', 'Not set');

  const handleAccountTypeSwitchConfirm = async () => {
    setAccountTypeConfirmOpen(false);
    await handleUpdateProfile();
  };

  // Memoize modal BEFORE any conditional returns (Rules of Hooks)
  const EditProfileModal = useMemo(() => (
    <Modal
      open={openEditModal}
      onClose={handleEditModalClose}
      aria-labelledby="edit-profile-modal"
      aria-describedby="edit-profile-form"
    >
      <Box
        component="form"
        onSubmit={(e) => {
          e.preventDefault();
          e.stopPropagation();
          return false;
        }}
        sx={{
          position: 'absolute',
          top: '50%',
          left: '50%',
          transform: 'translate(-50%, -50%)',
          width: { xs: 'calc(100% - 16px)', sm: 720 },
          maxWidth: 760,
          bgcolor: 'background.paper',
          borderRadius: 2,
          boxShadow: 24,
          outline: 'none',
          p: { xs: 1.5, sm: 2 },
        }}
      >
        <Box
          sx={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            mb: 1.5,
          }}
        >
          <Typography variant="subtitle1" component="h2" sx={{ color: 'text.primary', fontWeight: 600 }}>
            {t('my_account.edit_profile')}
          </Typography>
          <IconButton
            type="button"
            onClick={handleEditModalClose}
            aria-label="Close edit profile"
            size="small"
          >
            <CloseIcon fontSize="small" />
          </IconButton>
        </Box>

        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
          <Box
            sx={{
              display: 'flex',
              flexDirection: 'row',
              alignItems: 'center',
              gap: 1.5,
            }}
          >
            <Box sx={{
              width: { xs: 64, sm: 80 },
              height: { xs: 64, sm: 80 },
              flexShrink: 0,
              borderRadius: '50%',
              border: `2px dashed ${theme.palette.mode === 'dark' ? '#ffffff40' : '#00000040'}`,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              overflow: 'hidden',
              position: 'relative',
              backgroundColor: theme.palette.mode === 'dark' ? '#ffffff08' : '#00000008',
            }}>
              {editFormData.profileImage ? (
                <img
                  src={URL.createObjectURL(editFormData.profileImage)}
                  alt="Profile Preview"
                  style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                />
              ) : (profileData?.avator || user?.picture) ? (
                <img
                  src={profileData?.avator || user?.picture}
                  alt="Current profile"
                  style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                />
              ) : (
                <Typography variant="caption" color="text.secondary" sx={{ px: 0.5, textAlign: 'center', lineHeight: 1.2 }}>
                  {t('my_account.form.no_file_chosen')}
                </Typography>
              )}
              <input
                type="file"
                accept="image/*"
                onChange={handleFileChange}
                style={{
                  position: 'absolute',
                  top: 0,
                  left: 0,
                  width: '100%',
                  height: '100%',
                  opacity: 0,
                  cursor: 'pointer'
                }}
              />
            </Box>

            <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1 }}>
              <TextField
                fullWidth
                size="small"
                name="fullName"
                label={t('my_account.fields.full_name').replace(':', '')}
                value={editFormData.fullName}
                onChange={handleEditFormChange}
                helperText={orcidLocks.fullName ? 'Synced from ORCID' : undefined}
                disabled={orcidLocks.fullName}
                variant="outlined"
                sx={editFieldSx}
              />
              <TextField
                fullWidth
                size="small"
                name="email"
                label="Email"
                type="email"
                value={editFormData.email}
                onChange={handleEditFormChange}
                variant="outlined"
                sx={editFieldSx}
              />
            </Box>
          </Box>

          <Grid container spacing={1}>
            <Grid item xs={6}>
              <TextField
                fullWidth
                size="small"
                name="role"
                label="Role/Position"
                value={editFormData.role}
                onChange={handleEditFormChange}
                helperText={orcidLocks.role ? 'Synced from ORCID' : undefined}
                disabled={orcidLocks.role}
                variant="outlined"
                sx={editFieldSx}
              />
            </Grid>
            <Grid item xs={6}>
{orcidLocks.faculty ? (
                <TextField fullWidth size="small" label={t('my_account.fields.affiliation').replace(':', '')}
                  value={editFormData.faculty} disabled helperText="Synced from ORCID" sx={editFieldSx} />
              ) : (
              <FormControl fullWidth size="small">
                <InputLabel>{t('my_account.form.select_faculty')}</InputLabel>
                <Select
                  name="faculty"
                  value={editFormData.faculty}
                  onChange={handleEditFormChange}
                  label={t('my_account.form.select_faculty')}
                  sx={editFieldSx}
                >
                  {faculties.map((faculty) => (
                    <MenuItem key={faculty} value={faculty}>
                      {faculty}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              )}
            </Grid>
            <Grid item xs={6}>
{orcidLocks.country ? (
                <TextField fullWidth size="small" label="Country"
                  value={editFormData.country} disabled helperText="Synced from ORCID" sx={editFieldSx} />
              ) : (
              <FormControl fullWidth size="small">
                <InputLabel>{t('my_account.form.select_country')}</InputLabel>
                <Select
                  name="country"
                  value={editFormData.country}
                  onChange={handleEditFormChange}
                  label={t('my_account.form.select_country')}
                  sx={editFieldSx}
                >
                  {allCountries.map((country) => (
                    <MenuItem key={country} value={country}>
                      {country}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              )}
            </Grid>
            <Grid item xs={6}>
              <TextField
                fullWidth
                size="small"
                name="city"
                label="City"
                value={editFormData.city}
                onChange={handleEditFormChange}
                variant="outlined"
                sx={editFieldSx}
              />
            </Grid>
            <Grid item xs={12}>
              <TextField
                fullWidth
                size="small"
                name="location"
                label="Location (Custom)"
                value={editFormData.location}
                onChange={handleEditFormChange}
                variant="outlined"
                sx={editFieldSx}
              />
            </Grid>
            <Grid item xs={6}>
              <TextField
                fullWidth
                size="small"
                name="orcid_id"
                label="ORCID iD"
                placeholder="0000-0000-0000-0000"
                value={editFormData.orcid_id}
                onChange={handleEditFormChange}
                helperText={orcidLocks.orcid_id ? 'Synced from ORCID' : undefined}
                disabled={orcidLocks.orcid_id}
                variant="outlined"
                sx={editFieldSx}
              />
            </Grid>
            <Grid item xs={6}>
              <TextField
                fullWidth
                size="small"
                name="ror_id"
                label="ROR ID"
                value={editFormData.ror_id}
                onChange={handleEditFormChange}
                variant="outlined"
                sx={editFieldSx}
              />
            </Grid>
            <Grid item xs={6}>
              <FormControl fullWidth size="small">
                <InputLabel>{t('my_account.form.select_account_type')}</InputLabel>
                <Select
                  name="accountTypeId"
                  value={editFormData.accountTypeId}
                  onChange={handleEditFormChange}
                  label={t('my_account.form.select_account_type')}
                  sx={editFieldSx}
                >
                  {accountTypesList.map((accountType) => (
                    <MenuItem key={accountType.id} value={accountType.id}>
                      {accountType.account_type_name}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Grid>
          </Grid>

          <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.secondary', mt: 0.5 }}>
            Social Media Links
          </Typography>

          <Grid container spacing={1}>
            <Grid item xs={6}>
              <TextField
                fullWidth
                size="small"
                name="linkedin_profile_link"
                label="LinkedIn"
                placeholder="https://linkedin.com/in/username"
                value={editFormData.linkedin_profile_link}
                onChange={handleEditFormChange}
                variant="outlined"
                sx={editFieldSx}
              />
            </Grid>
            <Grid item xs={6}>
              <TextField
                fullWidth
                size="small"
                name="github_profile_link"
                label="GitHub"
                placeholder="https://github.com/username"
                value={editFormData.github_profile_link}
                onChange={handleEditFormChange}
                variant="outlined"
                sx={editFieldSx}
              />
            </Grid>
            <Grid item xs={6}>
              <TextField
                fullWidth
                size="small"
                name="x_profile_link"
                label="X (Twitter)"
                placeholder="https://x.com/username"
                value={editFormData.x_profile_link}
                onChange={handleEditFormChange}
                variant="outlined"
                sx={editFieldSx}
              />
            </Grid>
            <Grid item xs={6}>
              <TextField
                fullWidth
                size="small"
                name="facebook_profile_link"
                label="Facebook"
                placeholder="https://facebook.com/username"
                value={editFormData.facebook_profile_link}
                onChange={handleEditFormChange}
                variant="outlined"
                sx={editFieldSx}
              />
            </Grid>
            <Grid item xs={6}>
              <TextField
                fullWidth
                size="small"
                name="instagram_profile_link"
                label="Instagram"
                placeholder="https://instagram.com/username"
                value={editFormData.instagram_profile_link}
                onChange={handleEditFormChange}
                variant="outlined"
                sx={editFieldSx}
              />
            </Grid>
          </Grid>

          <Button
            fullWidth
            size="small"
            variant="contained"
            type="button"
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              if (isAccountTypeChanged) {
                setAccountTypeConfirmOpen(true);
                return;
              }
              handleUpdateProfile(e);
            }}
            sx={{
              mt: 0.5,
              py: 1,
              backgroundColor: theme.palette.mode === 'dark' ? '#141a3b' : '#1565c0',
              color: theme.palette.common.white,
              '&:hover': {
                backgroundColor: theme.palette.mode === 'dark'
                  ? alpha('#141a3b', 0.8)
                  : alpha('#1565c0', 0.8),
              }
            }}
          >
            {t('my_account.update_profile_btn')}
          </Button>
        </Box>
      </Box>
    </Modal>
  ), [openEditModal, editFormData, profileData, user, theme, t, editFieldSx, accountTypesList, handleEditModalClose, handleEditFormChange, handleFileChange, handleUpdateProfile, isAccountTypeChanged]);

  // Show loading state while checking authentication
  if (!isAuthenticated) {
    return (
      <Box
        sx={{
          minHeight: '100vh',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          backgroundColor: 'background.default'
        }}
      >
        <Typography>{t('my_account.loading')}</Typography>
      </Box>
    );
  }

  return (
    <Box sx={{ minHeight: '100vh', pt: 4, pb: 4, backgroundColor: 'background.content' }}>
      <Container maxWidth="xl">
        {/* Top Profile Section */}
        <Grid container spacing={3}>
          {/* Left Profile Column */}
          <Grid item xs={12} md={3}>
            <Paper 
              elevation={0} 
              sx={{ 
                p: 3, 
                borderRadius: 2,
                backgroundColor: 'background.paper',
                boxShadow: '0 2px 8px rgba(0,0,0,0.05)'
              }}
            >
              <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', mb: 3 }}>
                <input
                  ref={avatarInputRef}
                  hidden
                  type="file"
                  accept="image/*"
                  onChange={handleCardAvatarChange}
                />
                <Badge
                  overlap="circular"
                  anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
                  badgeContent={
                    <IconButton
                      size="small"
                      disabled={uploadingAvatar}
                      aria-label="Upload profile picture"
                      onClick={handleAvatarInputClick}
                      sx={{
                        width: 32,
                        height: 32,
                        bgcolor: '#1565c0',
                        color: 'white',
                        border: '2px solid',
                        borderColor: 'background.paper',
                        '&:hover': { bgcolor: alpha('#1565c0', 0.85) },
                      }}
                    >
                      <PhotoCameraIcon sx={{ fontSize: 16 }} />
                    </IconButton>
                  }
                >
                  <Box sx={{ position: 'relative' }}>
                    <Avatar
                      src={currentAvatarSrc}
                      alt={profileData?.full_name || user?.name || 'User'}
                      sx={{ width: 100, height: 100 }}
                    />
                    {uploadingAvatar && (
                      <Box
                        sx={{
                          position: 'absolute',
                          inset: 0,
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          borderRadius: '50%',
                          bgcolor: 'rgba(0,0,0,0.45)',
                        }}
                      >
                        <CircularProgress size={28} sx={{ color: 'white' }} />
                      </Box>
                    )}
                  </Box>
                </Badge>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mt: 1, mb: 0.5 }}>
                  <Button
                    variant="text"
                    size="small"
                    disabled={uploadingAvatar}
                    onClick={handleAvatarInputClick}
                    sx={{
                      minWidth: 0,
                      px: 1,
                      py: 0.25,
                      fontSize: '0.7rem',
                      fontWeight: 500,
                      color: '#1565c0',
                      textTransform: 'none',
                      lineHeight: 1.2,
                    }}
                  >
                    {t('my_account.change_photo')}
                  </Button>
                  {hasCustomAvatar && (
                    <>
                      <Typography component="span" sx={{ fontSize: '0.7rem', color: 'text.disabled' }} aria-hidden="true">·</Typography>
                      <Button
                        variant="text"
                        size="small"
                        disabled={uploadingAvatar}
                        onClick={() => setConfirmRemoveAvatar(true)}
                        sx={{
                          minWidth: 0,
                          px: 1,
                          py: 0.25,
                          fontSize: '0.7rem',
                          fontWeight: 500,
                          color: 'error.main',
                          textTransform: 'none',
                          lineHeight: 1.2,
                        }}
                      >
                        {t('my_account.remove_photo', 'Remove photo')}
                      </Button>
                    </>
                  )}
                </Box>
                <Dialog open={confirmRemoveAvatar} onClose={() => setConfirmRemoveAvatar(false)} maxWidth="xs" fullWidth>
                  <DialogTitle>{t('my_account.remove_photo_title', 'Remove profile photo?')}</DialogTitle>
                  <DialogContent>
                    <DialogContentText>
                      {t('my_account.remove_photo_body', 'Your profile will show the default avatar. You can upload a new photo at any time.')}
                    </DialogContentText>
                  </DialogContent>
                  <DialogActions>
                    <Button onClick={() => setConfirmRemoveAvatar(false)}>{t('common.cancel', 'Cancel')}</Button>
                    <Button color="error" variant="contained" onClick={handleRemoveAvatar} autoFocus>
                      {t('my_account.remove_photo', 'Remove photo')}
                    </Button>
                  </DialogActions>
                </Dialog>
                <Typography variant="h6" fontWeight={600}>
                  {profileData?.full_name || user?.name }
                </Typography>
                <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
                  {profileData?.email || user?.email}
                </Typography>
                <Chip
                  icon={<VerifiedUserIcon />}
                  label={t('my_account.verified_account')}
                  color="success"
                  variant="outlined"
                  sx={{ mb: 1 }}
                />
              </Box>
            </Paper>

          </Grid>

          {/* Right Statistics Grid */}
          <Grid item xs={12} md={9}>
            <Box sx={{ mb: 3, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Typography variant="h5" fontWeight={600}>
                {t('my_account.greeting')}, {profileData?.full_name || user?.name}
              </Typography>
              <Button
                variant="contained"
                startIcon={<AddIcon />}
                sx={{
                  backgroundColor: '#1565c0',
                  '&:hover': {
                    backgroundColor: alpha('#1565c0', 0.8)
                  }
                }}
                onClick={() => router.push('/assign-docid')}
              >
                {t('my_account.assign_docid_btn')}
              </Button>
            </Box>

            <Grid container spacing={2}>
              {[
                { title: 'Total DOCiDs', count: userStatistics?.total_publications || 0, icon: DescriptionIcon },
                { title: 'This Year', count: userStatistics?.publications_this_year || 0, icon: FolderIcon },
                { title: 'This Month', count: userStatistics?.publications_this_month || 0, icon: FolderIcon },
                { title: 'Cultural Heritage', count: 0, icon: FolderIcon },
                { title: 'Project', count: 0, icon: FolderIcon },
                { title: 'Funder', count: 0, icon: FolderIcon },
                { title: 'DMP', count: 0, icon: FolderIcon },
                { title: 'Favorite DOCiDs', count: 0, icon: StarIcon },
              ].map((category, index) => (
                <Grid item xs={12} sm={6} md={3} key={index}>
                  <Paper
                    elevation={0}
                    sx={{
                      p: 2,
                      borderRadius: 2,
                      backgroundColor: 'background.paper',
                      boxShadow: '0 2px 8px rgba(0,0,0,0.05)',
                    }}
                  >
                    <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
                      <Box
                        sx={{
                          width: 40,
                          height: 40,
                          borderRadius: 1,
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          backgroundColor: '#1565c0',
                          color: 'white',
                          mr: 2,
                        }}
                      >
                        <category.icon />
                      </Box>
                      <Typography variant="h4" fontWeight={600} color="primary">
                        {category.count}
                      </Typography>
                    </Box>
                    <Typography variant="body1" fontWeight={500}>
                      {category.title}
                    </Typography>
                  </Paper>
                </Grid>
              ))}
            </Grid>
          </Grid>
        </Grid>

        {/* Two Column Layout for Accordion and Table */}
        <Grid container spacing={3} sx={{ mt: 3 }}>
          {/* Left Column - Accordion */}
          <Grid item xs={12} md={6}>
            <Box>
              {accordionSections.map((section) => (
                <Accordion
                  key={section.id}
                  expanded={expanded === section.id}
                  onChange={handleAccordionChange(section.id)}
                  sx={{
                    mb: 1,
                    backgroundColor: 'background.paper',
                    boxShadow: '0 2px 8px rgba(0,0,0,0.05)',
                    '&:before': {
                      display: 'none',
                    },
                    borderRadius: '8px !important',
                    overflow: 'hidden',
                  }}
                >
                  <AccordionSummary
                    expandIcon={<ExpandMoreIcon />}
                    sx={{
                      backgroundColor: expanded === section.id ? '#1565c0' : 'background.paper',
                      color: expanded === section.id ? 'white' : 'text.primary',
                      '& .MuiAccordionSummary-expandIconWrapper': {
                        color: expanded === section.id ? 'white' : '#1565c0',
                      },
                      '&:hover': {
                        backgroundColor: expanded === section.id ? alpha('#1565c0', 0.8) : '#e3f2fd',
                      },
                    }}
                  >
                    <Typography variant="subtitle1" fontWeight={500}>
                      {section.title}
                    </Typography>
                  </AccordionSummary>
                  <AccordionDetails>
                    {section.content}
                  </AccordionDetails>
                </Accordion>
              ))}
            </Box>
          </Grid>

          {/* Right Column - Tables */}
          <Grid item xs={12} md={6}>
            {/* Drafts Table - Now First */}
            <Paper
              elevation={0}
              sx={{
                p: 2,
                borderRadius: 2,
                backgroundColor: 'background.paper',
                boxShadow: '0 2px 8px rgba(0,0,0,0.05)',
                mb: 3
              }}
            >
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
                <Typography variant="subtitle1" fontWeight={600}>
                  My Drafts ({userDrafts.length})
                </Typography>
              </Box>
              <Box sx={{ 
                width: '100%',
                backgroundColor: theme.palette.background.default,
                borderRadius: 1,
                overflow: 'auto'
              }}>
                <Table>
                  <TableHead>
                    <TableRow>
                      <TableCell 
                        sx={{ 
                          fontWeight: 600, 
                          backgroundColor: '#1565c0', 
                          color: 'white', 
                          width: '50%',
                          borderBottom: `1px solid ${theme.palette.divider}`
                        }}
                      >
                        Title
                      </TableCell>
                      <TableCell 
                        sx={{ 
                          fontWeight: 600, 
                          backgroundColor: '#1565c0', 
                          color: 'white', 
                          width: '30%',
                          borderBottom: `1px solid ${theme.palette.divider}`
                        }}
                      >
                        Resource Type
                      </TableCell>
                      <TableCell 
                        align="right" 
                        sx={{ 
                          fontWeight: 600, 
                          backgroundColor: '#1565c0', 
                          color: 'white', 
                          width: '20%',
                          borderBottom: `1px solid ${theme.palette.divider}`
                        }}
                      >
                        Action
                      </TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {draftsLoading ? (
                      <TableRow>
                        <TableCell 
                          colSpan={3} 
                          align="center"
                          sx={{ py: 4 }}
                        >
                          <CircularProgress size={30} />
                        </TableCell>
                      </TableRow>
                    ) : userDrafts.length === 0 ? (
                      <TableRow>
                        <TableCell 
                          colSpan={3} 
                          align="center"
                          sx={{ 
                            py: 4,
                            color: 'text.secondary',
                            fontStyle: 'italic'
                          }}
                        >
                          No drafts found
                        </TableCell>
                      </TableRow>
                    ) : (
                      userDrafts
                        .slice((draftsPage - 1) * itemsPerPage, draftsPage * itemsPerPage)
                        .map((draft) => {
                        let formData = draft.form_data;
                        if (typeof formData === 'string') {
                          try {
                            formData = JSON.parse(formData);
                          } catch (e) {
                            formData = {};
                          }
                        }
                        const title = formData?.docId?.title || 'Untitled Draft';
                        const resourceType = draft.resource_type_name || formData?.docId?.resourceType || 'Unknown';

                        return (
                          <TableRow 
                            key={draft.id} 
                            sx={{ 
                              '&:nth-of-type(odd)': { 
                                backgroundColor: theme.palette.mode === 'dark' 
                                  ? alpha(theme.palette.background.paper, 0.05)
                                  : alpha(theme.palette.background.paper, 0.9)
                              }, 
                              '&:nth-of-type(even)': { 
                                backgroundColor: theme.palette.background.paper 
                              }, 
                              '&:hover': { 
                                backgroundColor: theme.palette.action.hover 
                              },
                              '& .MuiTableCell-root': {
                                borderBottom: `1px solid ${theme.palette.divider}`,
                                color: theme.palette.text.primary
                              }
                            }}
                          >
                            <TableCell>
                              <Typography
                                sx={{
                                  display: '-webkit-box',
                                  WebkitLineClamp: 2,
                                  WebkitBoxOrient: 'vertical',
                                  overflow: 'hidden',
                                  lineHeight: 1.4,
                                  textTransform: 'capitalize'
                                }}
                              >
                                {title}
                              </Typography>
                            </TableCell>
                            <TableCell>
                              <Chip
                                label={resourceType}
                                size="small"
                                sx={{
                                  bgcolor: `${theme.palette.warning.main}12`,
                                  color: theme.palette.warning.main,
                                  fontWeight: 600,
                                  textTransform: 'capitalize'
                                }}
                              />
                            </TableCell>
                            <TableCell align="right">
                              <IconButton
                                size="small"
                                onClick={() => handleEditDraft(draft)}
                                sx={{
                                  color: '#1565c0',
                                  '&:hover': {
                                    backgroundColor: alpha('#1565c0', 0.1)
                                  }
                                }}
                              >
                                <EditIcon fontSize="small" />
                              </IconButton>
                              <IconButton
                                size="small"
                                onClick={() => handleDeleteDraftClick(draft)}
                                sx={{
                                  color: theme.palette.error.main,
                                  '&:hover': {
                                    backgroundColor: alpha(theme.palette.error.main, 0.1)
                                  }
                                }}
                              >
                                <DeleteIcon fontSize="small" />
                              </IconButton>
                            </TableCell>
                          </TableRow>
                        );
                      })
                    )}
                  </TableBody>
                </Table>
                <Box sx={{ 
                  display: 'flex', 
                  justifyContent: 'center', 
                  p: 2,
                  backgroundColor: theme.palette.background.paper
                }}>
                  <Pagination 
                    count={Math.ceil(userDrafts.length / itemsPerPage)} 
                    page={draftsPage}
                    onChange={(event, value) => setDraftsPage(value)}
                    color="primary" 
                    size="small"
                    sx={{
                      '& .MuiPaginationItem-root': {
                        color: theme.palette.text.primary,
                      },
                      '& .Mui-selected': {
                        backgroundColor: '#1565c0',
                        color: 'white',
                        '&:hover': {
                          backgroundColor: alpha('#1565c0', 0.8),
                        }
                      }
                    }} 
                  />
                </Box>
              </Box>
            </Paper>

            {/* Publications Table - Now Second */}
            <Paper
              elevation={0}
              sx={{
                p: 2,
                borderRadius: 2,
                backgroundColor: 'background.paper',
                boxShadow: '0 2px 8px rgba(0,0,0,0.05)',
              }}
            >
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
                <Typography variant="subtitle1" fontWeight={600}>
                  {t('my_account.table.my_publications')} ({userPublications.length})
                </Typography>
              </Box>
              <Box sx={{ 
                width: '100%',
                backgroundColor: theme.palette.background.default,
                borderRadius: 1,
                overflow: 'auto'
              }}>
                <Table>
                  <TableHead>
                    <TableRow>
                      <TableCell 
                        sx={{ 
                          fontWeight: 600, 
                          backgroundColor: '#1565c0', 
                          color: 'white', 
                          width: '200px',
                          borderBottom: `1px solid ${theme.palette.divider}`
                        }}
                      >
                        {t('my_account.table.docid')}
                      </TableCell>
                      <TableCell 
                        sx={{ 
                          fontWeight: 600, 
                          backgroundColor: '#1565c0', 
                          color: 'white', 
                          width: '60%',
                          borderBottom: `1px solid ${theme.palette.divider}`
                        }}
                      >
                        {t('my_account.table.title')}
                      </TableCell>
                      <TableCell 
                        align="right" 
                        sx={{ 
                          fontWeight: 600, 
                          backgroundColor: '#1565c0', 
                          color: 'white', 
                          width: '100px',
                          borderBottom: `1px solid ${theme.palette.divider}`
                        }}
                      >
                        {t('my_account.table.action')}
                      </TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {publicationsLoading ? (
                      <TableRow>
                        <TableCell 
                          colSpan={3} 
                          align="center"
                          sx={{ py: 4 }}
                        >
                          <CircularProgress size={30} />
                        </TableCell>
                      </TableRow>
                    ) : userPublications.length === 0 ? (
                      <TableRow>
                        <TableCell 
                          colSpan={3} 
                          align="center"
                          sx={{ 
                            py: 4,
                            color: 'text.secondary',
                            fontStyle: 'italic'
                          }}
                        >
                          {t('my_account.table.no_publications_found')}
                        </TableCell>
                      </TableRow>
                    ) : (
                      userPublications
                        .slice((publicationsPage - 1) * 5, publicationsPage * 5)
                        .map((publication, index) => (
                      <TableRow 
                          key={publication.id} 
                        sx={{ 
                          '&:nth-of-type(odd)': { 
                            backgroundColor: theme.palette.mode === 'dark' 
                              ? alpha(theme.palette.background.paper, 0.05)
                              : alpha(theme.palette.background.paper, 0.9)
                          }, 
                          '&:nth-of-type(even)': { 
                            backgroundColor: theme.palette.background.paper 
                          }, 
                          '&:hover': { 
                            backgroundColor: theme.palette.action.hover 
                          },
                          '& .MuiTableCell-root': {
                            borderBottom: `1px solid ${theme.palette.divider}`,
                            color: theme.palette.text.primary
                          }
                        }}
                      >
                        <TableCell>
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                              {publication.document_docid || publication.docid}
                            <IconButton
                              size="small"
                                onClick={() => navigator.clipboard.writeText(publication.document_docid || publication.docid)}
                              sx={{
                                color: '#1565c0',
                                '&:hover': {
                                  backgroundColor: alpha('#1565c0', 0.1)
                                }
                              }}
                            >
                              <ContentCopyIcon fontSize="small" />
                            </IconButton>
                          </Box>
                        </TableCell>
                          <TableCell>
                            <Typography
                              sx={{
                                display: '-webkit-box',
                                WebkitLineClamp: 2,
                                WebkitBoxOrient: 'vertical',
                                overflow: 'hidden',
                                lineHeight: 1.4
                              }}
                            >
                              {publication.document_title || publication.title}
                            </Typography>
                            {publication.deleted_at && (
                              <Chip
                                label={t('my_account.table.retired', 'Retired')}
                                size="small"
                                color="default"
                                variant="outlined"
                                sx={{ mt: 0.5 }}
                              />
                            )}
                          </TableCell>
                        <TableCell align="right">
                          <IconButton
                            size="small"
                              onClick={() => router.push(`/docid/${encodeURIComponent(publication.document_docid || publication.docid)}`)}
                            sx={{
                              color: '#1565c0',
                              '&:hover': {
                                backgroundColor: alpha('#1565c0', 0.1)
                              }
                            }}
                          >
                            <VisibilityIcon fontSize="small" />
                          </IconButton>
                          {!publication.deleted_at && (
                            <IconButton
                              size="small"
                              onClick={() => handleDeleteClick(publication)}
                              aria-label="Retire DOCiD"
                              sx={{
                                color: theme.palette.error.main,
                                '&:hover': {
                                  backgroundColor: alpha(theme.palette.error.main, 0.1)
                                }
                              }}
                            >
                              <DeleteIcon fontSize="small" />
                            </IconButton>
                          )}
                        </TableCell>
                      </TableRow>
                      ))
                    )}
                  </TableBody>
                </Table>
                <Box sx={{ 
                  display: 'flex', 
                  justifyContent: 'center', 
                  p: 2,
                  backgroundColor: theme.palette.background.paper
                }}>
                  <Pagination 
                    count={Math.ceil(userPublications.length / 5)} 
                    page={publicationsPage}
                    onChange={(event, value) => setPublicationsPage(value)}
                    color="primary" 
                    size="small"
                    sx={{
                      '& .MuiPaginationItem-root': {
                        color: theme.palette.text.primary,
                      },
                      '& .Mui-selected': {
                        backgroundColor: '#1565c0',
                        color: 'white',
                        '&:hover': {
                          backgroundColor: alpha('#1565c0', 0.8),
                        }
                      }
                    }} 
                  />
                </Box>
              </Box>
            </Paper>

          </Grid>
        </Grid>
        {EditProfileModal}
        <Dialog
          open={accountTypeConfirmOpen}
          onClose={() => setAccountTypeConfirmOpen(false)}
          sx={{ zIndex: (muiTheme) => muiTheme.zIndex.modal + 1 }}
        >
          <DialogTitle>{t('my_account.form.confirm_account_type_title')}</DialogTitle>
          <DialogContent>
            <DialogContentText>
              {t('my_account.form.confirm_account_type_message', {
                from: currentAccountTypeId ? accountTypeNameById(currentAccountTypeId) : t('my_account.basic_info.not_set', 'Not set'),
                to: accountTypeNameById(editFormData.accountTypeId),
              })}
            </DialogContentText>
          </DialogContent>
          <DialogActions>
            <Button onClick={() => setAccountTypeConfirmOpen(false)}>
              {t('my_account.form.confirm_account_type_cancel')}
            </Button>
            <Button variant="contained" onClick={handleAccountTypeSwitchConfirm}>
              {t('my_account.form.confirm_account_type_confirm')}
            </Button>
          </DialogActions>
        </Dialog>

        {/* Delete Confirmation Modal */}
        <Modal
          open={deleteConfirmOpen}
          onClose={handleDeleteCancel}
          aria-labelledby="delete-confirmation-modal"
        >
          <Box sx={{
            position: 'absolute',
            top: '50%',
            left: '50%',
            transform: 'translate(-50%, -50%)',
            width: { xs: '90%', sm: '400px' },
            bgcolor: 'background.paper',
            borderRadius: 2,
            boxShadow: 24,
            p: 4,
            outline: 'none',
          }}>
            <Typography variant="h6" component="h2" sx={{ mb: 2, color: 'text.primary' }}>
              Retire DOCiD?
            </Typography>
            <Typography sx={{ mb: 3, color: 'text.secondary' }}>
              Are you sure you want to retire "<strong>{publicationToDelete?.document_title || publicationToDelete?.title}</strong>"?
              {' '}The DOCiD will keep resolving, but its public page will only show a retired notice.
            </Typography>
            <Box sx={{ display: 'flex', gap: 2, justifyContent: 'flex-end' }}>
              <Button
                onClick={handleDeleteCancel}
                variant="outlined"
                sx={{
                  color: theme.palette.text.primary,
                  borderColor: theme.palette.divider
                }}
              >
                Cancel
              </Button>
              <Button
                onClick={handleDeleteConfirm}
                variant="contained"
                color="error"
                sx={{
                  backgroundColor: theme.palette.error.main,
                  '&:hover': {
                    backgroundColor: alpha(theme.palette.error.main, 0.8),
                  }
                }}
              >
                Retire
              </Button>
            </Box>
          </Box>
        </Modal>

        {/* Delete Draft Confirmation Modal */}
        <Modal
          open={deleteDraftConfirmOpen}
          onClose={handleDeleteDraftCancel}
          aria-labelledby="delete-draft-confirmation-modal"
        >
          <Box sx={{
            position: 'absolute',
            top: '50%',
            left: '50%',
            transform: 'translate(-50%, -50%)',
            width: { xs: '90%', sm: '400px' },
            bgcolor: 'background.paper',
            borderRadius: 2,
            boxShadow: 24,
            p: 4,
            outline: 'none',
          }}>
            <Typography variant="h6" component="h2" sx={{ mb: 2, color: 'text.primary' }}>
              Delete Draft?
            </Typography>
            <Typography sx={{ mb: 3, color: 'text.secondary' }}>
              Are you sure you want to delete this draft? This action cannot be undone.
            </Typography>
            <Box sx={{ display: 'flex', gap: 2, justifyContent: 'flex-end' }}>
              <Button
                onClick={handleDeleteDraftCancel}
                variant="outlined"
                sx={{
                  color: theme.palette.text.primary,
                  borderColor: theme.palette.divider
                }}
              >
                Cancel
              </Button>
              <Button
                onClick={handleDeleteDraftConfirm}
                variant="contained"
                color="error"
                sx={{
                  backgroundColor: theme.palette.error.main,
                  '&:hover': {
                    backgroundColor: alpha(theme.palette.error.main, 0.8),
                  }
                }}
              >
                Delete
              </Button>
            </Box>
          </Box>
        </Modal>
      </Container>
    </Box>
  );
};

export default MyAccountPage;