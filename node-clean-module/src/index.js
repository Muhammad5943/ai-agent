const Task = require('./models/Task');
const TaskRepository = require('./storage/TaskRepository');
const TaskService = require('./services/TaskService');
const TaskController = require('./controllers/TaskController');

/**
 * Create a pre-wired TaskController with a default storage file.
 * @param {string} storagePath - Path to the JSON storage file. Defaults to './tasks.json'.
 * @returns {TaskController}
 */
function createTaskController(storagePath = './tasks.json') {
  const repository = new TaskRepository(storagePath);
  const service = new TaskService(repository);
  return new TaskController(service);
}

module.exports = {
  Task,
  TaskRepository,
  TaskService,
  TaskController,
  createTaskController,
};