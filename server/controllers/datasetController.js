const Dataset = require('../models/Dataset');
const Purchase = require('../models/Purchase');
const User = require('../models/User');
const path = require('path');
const fs = require('fs');
const csv = require('csv-parser');
const { spawn } = require('child_process');

const TIER_LIMITS = {
  basic: 5,
  pro: 20,
  enterprise: Infinity
};

/**
 * @desc    Upload a new dataset, check subscription, and trigger the full anonymization and analysis pipeline
 * @route   POST /api/datasets/upload
 * @access  Private (Sellers only)
 */
const uploadDataset = async (req, res) => {
  try {
    const seller = await User.findById(req.user.id);

    // Subscription and validation checks
    if (seller.subscription.tier === 'none') {
      return res.status(403).json({ message: 'You must have an active subscription to upload datasets.' });
    }
    const limit = TIER_LIMITS[seller.subscription.tier];
    if (seller.subscription.uploadCount >= limit) {
      return res.status(403).json({ message: `You have reached your upload limit of ${limit} for the ${seller.subscription.tier} plan.` });
    }
    if (!req.file) {
      return res.status(400).json({ message: 'Please upload a file.' });
    }
    const { title, description, price, isListed, category } = req.body;
    if (!title || !description || price === undefined) {
      return res.status(400).json({ message: 'Please provide title, description, and price.' });
    }

    // Save initial dataset record with 'processing' status
    const newDataset = new Dataset({
      seller: req.user.id,
      title, description, price, category,
      isListed: isListed === 'true',
      status: 'processing',
      originalFileName: req.file.originalname,
      filePath: req.file.path,
      fileType: req.file.mimetype,
      fileSize: req.file.size,
    });
    await newDataset.save();

    seller.subscription.uploadCount += 1;
    await seller.save();
    
    // Respond to the user immediately so the frontend doesn't time out
    res.status(201).json(newDataset);

    // --- Start Background Processing ---
    const inputPath = path.resolve(newDataset.filePath);
    const anonymizedPath = path.resolve(req.file.destination, `anonymized-${newDataset._id}.csv`);

    const anonymizeProcess = spawn('python', [path.resolve('./anonymize.py'), inputPath, anonymizedPath]);
    
    anonymizeProcess.stderr.on('data', (data) => console.error(`Anonymize Script Error for ${newDataset._id}: ${data}`));

    anonymizeProcess.on('close', async (code) => {
      if (code !== 0) {
        newDataset.status = 'failed';
        await newDataset.save();
        console.error(`Anonymization failed for dataset ${newDataset._id}.`);
        return;
      }

      // Anonymization successful, update status and proceed to analysis
      newDataset.status = 'analyzing';
      newDataset.anonymizedFilePath = anonymizedPath;
      
      // Count datapoints from the anonymized file
      let dataPoints = 0;
      fs.createReadStream(anonymizedPath).pipe(csv()).on('data', () => dataPoints++)
        .on('end', async () => {
            newDataset.dataPoints = dataPoints;
            await newDataset.save();
            console.log(`Dataset ${newDataset._id} successfully anonymized. Starting performance analysis.`);

            // --- Start Performance Analysis ---
            const insightsDir = path.resolve('./public/insights', newDataset._id.toString());
            if (!fs.existsSync(insightsDir)) {
                fs.mkdirSync(insightsDir, { recursive: true });
            }

            const analysisProcess = spawn('python', [
                path.resolve('./performance_analyzer.py'),
                inputPath,
                anonymizedPath,
                'Conversion', // Target column for your models
                insightsDir
            ]);

            let analysisOutput = '';
            analysisProcess.stdout.on('data', (data) => {
                analysisOutput += data.toString();
            });

            let analysisError = '';
            analysisProcess.stderr.on('data', (data) => {
                analysisError += data.toString();
            });

            analysisProcess.on('close', async (analysisCode) => {
                if (analysisCode !== 0) {
                    console.error(`Analysis Script Error for ${newDataset._id}: ${analysisError}`);
                    newDataset.status = 'failed';
                    await newDataset.save();
                    return;
                }
                try {
                    const results = JSON.parse(analysisOutput);
                    if (results.error) throw new Error(results.error);

                    newDataset.insightCharts.dotPlotPath = results.dotPlotPath;
                    newDataset.accuracyComparison = results.accuracy_scores;
                    newDataset.status = 'complete'; // Final success status
                    await newDataset.save();
                    console.log(`Performance analysis for dataset ${newDataset._id} completed successfully.`);
                } catch (e) {
                    console.error(`Error parsing analysis output for ${newDataset._id}:`, e);
                    newDataset.status = 'failed';
                    await newDataset.save();
                }
            });
        });
    });
  } catch (error) {
    console.error('Upload Error:', error);
    res.status(500).json({ message: 'Server error during upload initiation.' });
  }
};


// --- All other functions remain unchanged but now operate on the processed data ---

const getMyDatasets = async (req, res) => {
  try {
    const datasets = await Dataset.find({ seller: req.user.id }).sort({ createdAt: -1 });
    res.json(datasets);
  } catch (error) {
    res.status(500).json({ message: error.message });
  }
};

const getMarketplaceDatasets = async (req, res) => {
  try {
    const userPurchases = await Purchase.find({ buyer: req.user.id }).select('dataset');
    const purchasedDatasetIds = userPurchases.map(p => p.dataset);
    const datasets = await Dataset.find({
      isListed: true,
      status: 'complete', // Only show datasets that have been fully processed and analyzed
      _id: { $nin: purchasedDatasetIds }
    }).populate('seller', 'name');
    res.json(datasets);
  } catch (error) {
    res.status(500).json({ message: 'Server error' });
  }
};

const previewDataset = async (req, res) => {
    try {
        const dataset = await Dataset.findByIdAndUpdate(req.params.id, { $inc: { views: 1 } }, { new: true });
        if (!dataset || !dataset.anonymizedFilePath) {
            return res.status(404).json({ message: 'Anonymized dataset not found or still processing.' });
        }
        if (dataset.status === 'processing' || dataset.status === 'analyzing') {
             return res.status(400).json({ message: 'Dataset is still being processed. Preview not yet available.' });
        }

        const results = [];
        fs.createReadStream(path.resolve(dataset.anonymizedFilePath))
            .pipe(csv())
            .on('data', (data) => { if (results.length < 5) results.push(data); })
            .on('end', () => res.json({ headers: results.length > 0 ? Object.keys(results[0]) : [], rows: results }))
            .on('error', () => res.status(500).json({ message: 'Error reading file for preview.' }));
    } catch (error) {
        res.status(500).json({ message: 'Server error' });
    }
};

const updateDatasetListing = async (req, res) => {
  try {
    const dataset = await Dataset.findById(req.params.id);
    if (!dataset) return res.status(404).json({ message: 'Dataset not found' });
    if (dataset.seller.toString() !== req.user.id) return res.status(401).json({ message: 'User not authorized' });
    if (dataset.status !== 'complete') {
      return res.status(400).json({ message: 'Dataset is still processing and cannot be listed.' });
    }
    dataset.isListed = req.body.isListed;
    const updatedDataset = await dataset.save();
    res.json(updatedDataset);
  } catch (error) {
    res.status(500).json({ message: 'Server error' });
  }
};

const downloadDataset = async (req, res) => {
  try {
    const purchaseRecord = await Purchase.findOne({ buyer: req.user.id, dataset: req.params.id });
    if (!purchaseRecord) return res.status(403).json({ message: 'You have not purchased this dataset.' });
    
    const dataset = await Dataset.findById(req.params.id);
    if (!dataset || !dataset.anonymizedFilePath) {
      return res.status(404).json({ message: 'Anonymized dataset file not found.' });
    }
    res.download(path.resolve(dataset.anonymizedFilePath), `purchased_${dataset.originalFileName}`);
  } catch (error) {
    res.status(500).json({ message: 'Server error' });
  }
};

const downloadAnonymizedDataset = async (req, res) => {
    try {
        const dataset = await Dataset.findById(req.params.id);
        if (!dataset) return res.status(404).json({ message: 'Dataset not found.' });
        if (dataset.seller.toString() !== req.user.id) return res.status(403).json({ message: 'Access denied.' });
        if (dataset.status !== 'complete' || !dataset.anonymizedFilePath) {
            return res.status(400).json({ message: 'Anonymized file is not yet available for download.' });
        }
        res.download(path.resolve(dataset.anonymizedFilePath), `anonymized_${dataset.originalFileName}`);
    } catch (error) {
        res.status(500).json({ message: 'Server error' });
    }
};

module.exports = {
  uploadDataset,
  getMyDatasets,
  getMarketplaceDatasets,
  previewDataset,
  updateDatasetListing,
  downloadDataset,
  downloadAnonymizedDataset,
};

