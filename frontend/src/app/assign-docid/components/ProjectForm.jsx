"use client";

import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Autocomplete,
  ListItemButton,
  ListItemText,
  Box,
  Typography,
  Button,
  Modal,
  TextField,
  Paper,
  CircularProgress,
  Alert,
  List,
  ListItem,
  IconButton,
  Grid,
  Divider,
  Tabs,
  Tab,
  useTheme
} from '@mui/material';
import {
  Add as AddIcon,
  Delete as DeleteIcon,
  Search as SearchIcon,
  Work as ProjectIcon,
  Close as CloseIcon
} from '@mui/icons-material';
import axios from 'axios';
import { useTranslation } from 'react-i18next';

const ORCID_PATTERN = /(\d{4}-\d{4}-\d{4}-\d{3}[\dX])/i;
const TITLE_SEARCH_MIN_CHARS = 3;
const TITLE_SEARCH_DELAY_MS = 400;

// "2024–2025", "2024", or '' when the RAiD has no start date
const formatRaidYears = (result) => {
  const startYear = result.start_date?.slice(0, 4);
  const endYear = result.end_date?.slice(0, 4);
  if (!startYear) return '';
  return endYear && endYear !== startYear ? `${startYear}–${endYear}` : startYear;
};

// "https://raid.org/10.26259/0e59e9a5/" -> "10.26259/0e59e9a5"
const toBareRaidId = (value) => (value || '').trim().replace(/^https?:\/\/[^/]+\//, '').replace(/\/$/, '');

// creators: this DOCiD's creators ({ givenName, familyName, orcidId }); their ORCIDs
// drive the "Suggested from your creators' ORCIDs" list.
const ProjectForm = ({ formData, updateFormData, creators = [] }) => {
  const theme = useTheme();
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [raidId, setRaidId] = useState('');
  const [currentProject, setCurrentProject] = useState(null);
  const [isSearching, setIsSearching] = useState(false);
  const [error, setError] = useState('');
  const [titleQuery, setTitleQuery] = useState('');
  const [selectedTitleResult, setSelectedTitleResult] = useState(null);
  const [titleResults, setTitleResults] = useState([]);
  const [titleResultsTotal, setTitleResultsTotal] = useState(0);
  const [isTitleSearching, setIsTitleSearching] = useState(false);
  const [titleSearchError, setTitleSearchError] = useState('');
  const latestTitleSearchNumber = useRef(0);
  const [creatorSuggestions, setCreatorSuggestions] = useState([]);
  const [isLoadingSuggestions, setIsLoadingSuggestions] = useState(false);
  const [suggestionsFailed, setSuggestionsFailed] = useState(false);

  const creatorNamesByOrcid = useMemo(() => {
    const namesByOrcid = {};
    (creators || []).forEach((creator) => {
      const orcidMatch = ORCID_PATTERN.exec(creator?.orcidId || '');
      if (orcidMatch) {
        const orcid = orcidMatch[1].toUpperCase();
        namesByOrcid[orcid] = [creator.givenName, creator.familyName].filter(Boolean).join(' ') || orcid;
      }
    });
    return namesByOrcid;
  }, [creators]);
  const creatorOrcidsKey = Object.keys(creatorNamesByOrcid).join(',');

  const addedRaidIds = useMemo(
    () => new Set((formData.projects || []).map((project) => toBareRaidId(project.raidId)).filter(Boolean)),
    [formData.projects]
  );

  // Suggestions: RAiDs that list any of the creators' ORCIDs, loaded when the dialog opens
  useEffect(() => {
    if (!open || !creatorOrcidsKey) return undefined;
    let isCancelled = false;
    const params = new URLSearchParams();
    creatorOrcidsKey.split(',').forEach((orcid) => params.append('orcid', orcid));
    setIsLoadingSuggestions(true);
    setSuggestionsFailed(false);
    axios.get(`/api/raid/by-contributor?${params.toString()}`)
      .then((response) => {
        if (!isCancelled) setCreatorSuggestions(response.data.results || []);
      })
      .catch(() => {
        if (!isCancelled) {
          setCreatorSuggestions([]);
          setSuggestionsFailed(true);
        }
      })
      .finally(() => {
        if (!isCancelled) setIsLoadingSuggestions(false);
      });
    return () => { isCancelled = true; };
  }, [open, creatorOrcidsKey]);

  // Title search: waits for a pause in typing; only the latest search may update the list
  useEffect(() => {
    const query = titleQuery.trim();
    setTitleSearchError('');
    if (query.length < TITLE_SEARCH_MIN_CHARS) {
      latestTitleSearchNumber.current += 1;
      setTitleResults([]);
      setTitleResultsTotal(0);
      setIsTitleSearching(false);
      return undefined;
    }
    // Picking a result puts its title in the box; that is not a new search
    if (selectedTitleResult && query === selectedTitleResult.title) return undefined;

    const searchNumber = ++latestTitleSearchNumber.current;
    setIsTitleSearching(true);
    const searchTimer = setTimeout(async () => {
      try {
        const response = await axios.get(`/api/raid/search?q=${encodeURIComponent(query)}`);
        if (searchNumber !== latestTitleSearchNumber.current) return;
        setTitleResults(response.data.results || []);
        setTitleResultsTotal(response.data.total || 0);
      } catch (searchError) {
        if (searchNumber !== latestTitleSearchNumber.current) return;
        setTitleResults([]);
        setTitleResultsTotal(0);
        setTitleSearchError(searchError.response?.data?.error || t('assign_docid.projects_form.errors.failed_to_fetch'));
      } finally {
        if (searchNumber === latestTitleSearchNumber.current) setIsTitleSearching(false);
      }
    }, TITLE_SEARCH_DELAY_MS);
    return () => clearTimeout(searchTimer);
  }, [titleQuery]);

  const resetTitleSearch = () => {
    setTitleQuery('');
    setSelectedTitleResult(null);
    setTitleResults([]);
    setTitleResultsTotal(0);
    setTitleSearchError('');
  };

  // A pick from the title search or the suggestions: no second lookup needed
  const selectRaidResult = (result) => {
    if (!result) return;
    setCurrentProject({
      title: result.title,
      description: result.description,
      raidId: result.raid_id
    });
    setRaidId(result.raid_id);
    setError('');
  };
  const [activeTab, setActiveTab] = useState(0);
  const [manualProject, setManualProject] = useState({
    title: '',
    description: '',
    institution: '',
    startDate: '',
    endDate: ''
  });

  const handleModalOpen = () => {
    setOpen(true);
    setRaidId('');
    setCurrentProject(null);
    setError('');
    resetTitleSearch();
  };

  const handleModalClose = () => {
    setOpen(false);
    setRaidId('');
    setCurrentProject(null);
    setError('');
    resetTitleSearch();
  };

  const handleTabChange = (event, newValue) => {
    setActiveTab(newValue);
    setRaidId('');
    setCurrentProject(null);
    setError('');
  };

  const handleRaidIdChange = (event) => {
    setRaidId(event.target.value);
    setError('');
  };

  const handleFindProject = async () => {
    setIsSearching(true);
    setError('');

    if (!raidId.trim()) {
      setError(t('assign_docid.projects_form.errors.raid_id_required'));
      setIsSearching(false);
      return;
    }

    try {
      const response = await axios.get(
        `/api/raid/get-raid?raid_url=${encodeURIComponent(raidId)}`,
        {
          headers: {
            'Accept': 'application/json',
          },
        }
      );

      const data = response.data;
      
      if (response.status !== 200) {
        // If the API returned an error message, use it
        if (data && data.error) {
          throw new Error(data.error);
        }
        throw new Error(t('assign_docid.projects_form.errors.failed_to_fetch'));
      }
      
      setCurrentProject({
        title: data.title?.[0]?.text || '',
        description: data.description?.[0]?.text || '',
        raidId: raidId
      });
    } catch (error) {
      console.error('Error fetching project:', error);
      // Show the specific error message from the API or a generic one
      setError(error.response?.data?.error || error.message || t('assign_docid.projects_form.errors.failed_retrieve_data'));
    } finally {
      setIsSearching(false);
    }
  };

  const handleManualProjectChange = (field) => (event) => {
    setManualProject({
      ...manualProject,
      [field]: event.target.value
    });
  };

  const handleAddManualProject = () => {
    if (manualProject.title && manualProject.institution) {
      const newProjects = [...(formData.projects || []), manualProject];
      updateFormData({ ...formData, projects: newProjects });
      handleModalClose();
    }
  };

  const handleAddProject = () => {
    if (currentProject) {
      const newProjects = [...(formData.projects || []), currentProject];
      updateFormData({ ...formData, projects: newProjects });
      handleModalClose();
    }
  };

  const handleRemoveProject = (index) => {
    const newProjects = [...formData.projects];
    newProjects.splice(index, 1);
    updateFormData({ ...formData, projects: newProjects });
  };

  return (
    <Box>
      <Box sx={{ 
        display: 'flex', 
        justifyContent: 'space-between', 
        alignItems: 'center',
        mb: 2
      }}>
        <Typography 
          variant="h6" 
          sx={{ 
            color: theme.palette.text.primary,
            fontWeight: 600,
            fontSize: '1.25rem'
          }}
        >
          {t('assign_docid.projects_form.title')}
        </Typography>
        <Button
          variant="contained"
          startIcon={<AddIcon />}
          onClick={handleModalOpen}
          sx={{
            bgcolor: theme.palette.mode === 'dark' ? '#2e7d32' : '#4caf50',
            color: theme.palette.common.white,
            '&:hover': { 
              bgcolor: theme.palette.mode === 'dark' ? '#1b5e20' : '#388e3c' 
            }
          }}
        >
          {t('assign_docid.projects_form.add')}
        </Button>
      </Box>

      <Divider sx={{ mb: 3 }} />

      {formData.projects && formData.projects.length > 0 ? (
        <Box sx={{ width: '100%' }}>
          {formData.projects.map((project, index) => (
            <Paper
              key={index}
              elevation={1}
              sx={{ 
                mb: 2, 
                borderRadius: 1,
                p: 3,
                position: 'relative',
                bgcolor: theme.palette.background.paper,
                border: `1px solid ${theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.12)' : theme.palette.divider}`
              }}
            >
              <Box sx={{ 
                mb: 3,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between'
              }}>
                <Typography variant="h6" sx={{ color: theme.palette.primary.main }}>
                  {t('assign_docid.projects_form.project_number', { number: index + 1 })}
                </Typography>
                <IconButton 
                  onClick={() => handleRemoveProject(index)}
                  sx={{ 
                    color: theme.palette.error.main,
                    '&:hover': {
                      bgcolor: theme.palette.action.hover
                    }
                  }}
                >
                  <DeleteIcon />
                </IconButton>
              </Box>

              <Grid container spacing={3}>
                <Grid item xs={12}>
                  <TextField
                    fullWidth
                    label={t('assign_docid.projects_form.project_title')}
                    value={project.title}
                    InputProps={{
                      readOnly: true,
                      sx: { 
                        bgcolor: theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.05)' : '#f5f5f5'
                      }
                    }}
                    sx={{
                      '& .MuiOutlinedInput-root': {
                        '& fieldset': {
                          borderColor: theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.12)' : theme.palette.divider
                        }
                      }
                    }}
                  />
                </Grid>
                <Grid item xs={12}>
                  <TextField
                    fullWidth
                    label={t('assign_docid.projects_form.project_description')}
                    value={project.description || 'N/A'}
                    multiline
                    rows={4}
                    InputProps={{
                      readOnly: true,
                      sx: { 
                        bgcolor: theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.05)' : '#f5f5f5'
                      }
                    }}
                    sx={{
                      '& .MuiOutlinedInput-root': {
                        '& fieldset': {
                          borderColor: theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.12)' : theme.palette.divider
                        }
                      }
                    }}
                  />
                </Grid>
              </Grid>
            </Paper>
          ))}
        </Box>
      ) : (
        <Typography variant="body2" sx={{ 
          textAlign: 'center', 
          py: 4,
          color: theme.palette.text.secondary 
        }}>
          {t('assign_docid.projects_form.no_projects')}
        </Typography>
      )}

      <Modal
        open={open}
        onClose={handleModalClose}
        aria-labelledby="modal-title"
      >
        <Box sx={{
          position: 'absolute',
          top: '50%',
          left: '50%',
          transform: 'translate(-50%, -50%)',
          width: '100%',
          maxWidth: 800,
          bgcolor: theme.palette.background.paper,
          borderRadius: 1,
          boxShadow: 24,
          maxHeight: '90vh',
          overflow: 'auto'
        }}>
          <Box sx={{
            bgcolor: theme.palette.mode === 'dark' ? '#141a3b' : theme.palette.primary.main,
            color: theme.palette.common.white,
            p: 2,
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center'
          }}>
            <Typography variant="h6" component="h2">
              {t('assign_docid.projects_form.add_project')}
            </Typography>
            <IconButton 
              onClick={handleModalClose}
              sx={{ color: theme.palette.common.white }}
            >
              <CloseIcon />
            </IconButton>
          </Box>

          <Box sx={{ 
            p: 3,
            '& .MuiTextField-root': {
              '& .MuiOutlinedInput-root': {
                '& fieldset': {
                  borderColor: theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.12)' : theme.palette.divider
                },
                '&:hover fieldset': {
                  borderColor: theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.2)' : theme.palette.primary.main
                },
                '&.Mui-focused fieldset': {
                  borderColor: theme.palette.primary.main
                }
              },
              '& .MuiInputLabel-root': {
                color: theme.palette.text.secondary,
                '&.Mui-focused': {
                  color: theme.palette.primary.main
                }
              },
              '& .MuiInputBase-input': {
                color: theme.palette.text.primary
              }
            }
          }}>
            <Grid container spacing={3}>
              {creatorOrcidsKey && (
                <Grid item xs={12}>
                  <Typography variant="subtitle2" sx={{ mb: 1, color: theme.palette.text.primary }}>
                    {t('assign_docid.projects_form.suggested_heading')}
                  </Typography>
                  {isLoadingSuggestions ? (
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                      <CircularProgress size={18} />
                      <Typography variant="body2" color="text.secondary">
                        {t('assign_docid.projects_form.searching')}
                      </Typography>
                    </Box>
                  ) : suggestionsFailed ? (
                    <Typography variant="body2" color="text.secondary">
                      {t('assign_docid.projects_form.suggested_unavailable')}
                    </Typography>
                  ) : creatorSuggestions.length === 0 ? (
                    <Typography variant="body2" color="text.secondary">
                      {t('assign_docid.projects_form.suggested_none')}
                    </Typography>
                  ) : (
                    <List
                      dense
                      disablePadding
                      sx={{
                        maxHeight: 220,
                        overflow: 'auto',
                        borderRadius: 1,
                        border: `1px solid ${theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.12)' : theme.palette.divider}`
                      }}
                    >
                      {creatorSuggestions.map((suggestion) => {
                        const isAlreadyAdded = addedRaidIds.has(suggestion.raid_id);
                        const creatorNames = (suggestion.matched_orcids || [])
                          .map((orcid) => creatorNamesByOrcid[orcid] || orcid)
                          .join(', ');
                        return (
                          <ListItemButton
                            key={suggestion.link}
                            disabled={isAlreadyAdded}
                            selected={currentProject?.raidId === suggestion.raid_id}
                            onClick={() => selectRaidResult(suggestion)}
                          >
                            <ListItemText
                              primary={suggestion.title || suggestion.raid_id}
                              secondary={[
                                suggestion.raid_id,
                                formatRaidYears(suggestion),
                                creatorNames,
                                isAlreadyAdded && t('assign_docid.projects_form.already_added')
                              ].filter(Boolean).join(' · ')}
                            />
                          </ListItemButton>
                        );
                      })}
                    </List>
                  )}
                </Grid>
              )}

              <Grid item xs={12}>
                <Autocomplete
                  options={titleResults}
                  value={selectedTitleResult}
                  inputValue={titleQuery}
                  onInputChange={(event, newInputValue, reason) => {
                    setTitleQuery(newInputValue);
                    if (reason === 'input') setSelectedTitleResult(null);
                  }}
                  onChange={(event, result) => {
                    setSelectedTitleResult(result);
                    selectRaidResult(result);
                  }}
                  clearOnBlur={false}
                  filterOptions={(options) => options}
                  getOptionLabel={(option) => option.title || option.raid_id}
                  isOptionEqualToValue={(option, value) => option.link === value.link}
                  getOptionDisabled={(option) => addedRaidIds.has(option.raid_id)}
                  loading={isTitleSearching}
                  loadingText={t('assign_docid.projects_form.searching')}
                  noOptionsText={
                    titleQuery.trim().length < TITLE_SEARCH_MIN_CHARS
                      ? t('assign_docid.projects_form.search_min_chars')
                      : titleSearchError || t('assign_docid.projects_form.search_no_results')
                  }
                  renderOption={(props, option) => {
                    const { key, ...optionProps } = props;
                    return (
                      <li key={option.link} {...optionProps}>
                        <Box>
                          <Typography variant="body2" sx={{ fontWeight: 500 }}>
                            {option.title || option.raid_id}
                          </Typography>
                          <Typography variant="caption" color="text.secondary">
                            {[
                              option.raid_id,
                              formatRaidYears(option),
                              addedRaidIds.has(option.raid_id) && t('assign_docid.projects_form.already_added')
                            ].filter(Boolean).join(' · ')}
                          </Typography>
                        </Box>
                      </li>
                    );
                  }}
                  renderInput={(params) => (
                    <TextField
                      {...params}
                      label={t('assign_docid.projects_form.search_by_title')}
                      placeholder={t('assign_docid.projects_form.search_placeholder')}
                      error={Boolean(titleSearchError)}
                      helperText={
                        titleSearchError ||
                        (titleResultsTotal > titleResults.length
                          ? t('assign_docid.projects_form.search_more_results', {
                              shown: titleResults.length,
                              total: titleResultsTotal
                            })
                          : ' ')
                      }
                      InputProps={{
                        ...params.InputProps,
                        endAdornment: (
                          <>
                            {isTitleSearching && <CircularProgress size={18} color="inherit" />}
                            {params.InputProps.endAdornment}
                          </>
                        )
                      }}
                    />
                  )}
                />
              </Grid>

              <Grid item xs={12}>
                <Typography variant="subtitle2" sx={{ mb: 1, color: theme.palette.text.secondary }}>
                  {t('assign_docid.projects_form.or_enter_raid_id')}
                </Typography>
                <Box sx={{ display: 'flex', gap: 2 }}>
                  <TextField
                    sx={{ flex: 1 }}
                    label={t('assign_docid.projects_form.raid_url')}
                    value={raidId}
                    onChange={handleRaidIdChange}
                    placeholder="e.g., https://raid.org/10.26259/0e59e9a5"
                    error={Boolean(error)}
                    helperText={error || "Enter the RAiD ID or its raid.org link"}
                  />
                  <Button
                    variant="contained"
                    startIcon={isSearching ? <CircularProgress size={20} color="inherit" /> : <SearchIcon />}
                    onClick={handleFindProject}
                    disabled={isSearching || !raidId.trim()}
                    sx={{ 
                      minWidth: '150px',
                      bgcolor: theme.palette.mode === 'dark' ? '#141a3b' : theme.palette.primary.main,
                      color: theme.palette.common.white,
                      '&:hover': {
                        bgcolor: theme.palette.mode === 'dark' ? '#1c2552' : theme.palette.primary.dark
                      }
                    }}
                  >
                    {isSearching ? t('assign_docid.projects_form.searching') : t('assign_docid.projects_form.find_project')}
                  </Button>
                </Box>
              </Grid>

              {currentProject && (
                <Grid item xs={12}>
                  <Alert 
                    severity="success" 
                    sx={{ 
                      mb: 2,
                      bgcolor: theme.palette.mode === 'dark' ? 'rgba(40, 167, 69, 0.1)' : undefined
                    }}
                  >
                    {t('assign_docid.projects_form.project_found')}
                  </Alert>
                  <Paper 
                    sx={{ 
                      p: 2,
                      bgcolor: theme.palette.background.paper,
                      border: `1px solid ${theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.12)' : theme.palette.divider}`
                    }}
                  >
                    <TextField
                      fullWidth
                      label={t('assign_docid.projects_form.title')}
                      value={currentProject.title}
                      InputProps={{ 
                        readOnly: true,
                        sx: { 
                          bgcolor: theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.05)' : '#f5f5f5'
                        }
                      }}
                      sx={{ mb: 2 }}
                    />
                    <TextField
                      fullWidth
                      label={t('assign_docid.projects_form.description')}
                      value={currentProject.description}
                      InputProps={{ 
                        readOnly: true,
                        sx: { 
                          bgcolor: theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.05)' : '#f5f5f5'
                        }
                      }}
                      multiline
                      rows={4}
                    />
                  </Paper>
                  <Box sx={{ display: 'flex', justifyContent: 'flex-end', gap: 2, mt: 2 }}>
                    <Button
                      variant="contained"
                      onClick={handleAddProject}
                      sx={{
                        bgcolor: theme.palette.mode === 'dark' ? '#141a3b' : theme.palette.primary.main,
                        color: theme.palette.common.white,
                        '&:hover': {
                          bgcolor: theme.palette.mode === 'dark' ? '#1c2552' : theme.palette.primary.dark
                        }
                      }}
                    >
                      {t('assign_docid.projects_form.add_project')}
                    </Button>
                  </Box>
                </Grid>
              )}

              <Grid item xs={12}>
                <Divider sx={{ 
                  my: 2,
                  borderColor: theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.12)' : theme.palette.divider
                }} />
                <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
                  {t('assign_docid.projects_form.coverage_note')}
                </Typography>
                <Button
                  variant="outlined"
                  startIcon={<SearchIcon />}
                  onClick={() => window.open('https://raid.org/', '_blank')}
                  fullWidth
                  sx={{ 
                    height: '56px',
                    borderColor: theme.palette.mode === 'dark' ? 'rgba(255, 255, 255, 0.12)' : theme.palette.divider,
                    color: theme.palette.text.primary,
                    '&:hover': {
                      borderColor: theme.palette.primary.main,
                      bgcolor: theme.palette.action.hover
                    }
                  }}
                >
                  {t('assign_docid.projects_form.get_raid_id')}
                </Button>
              </Grid>
            </Grid>
          </Box>
        </Box>
      </Modal>
    </Box>
  );
};

export default ProjectForm; 