const TaskService = require('../services/TaskService');
const TaskRepository = require('../storage/TaskRepository');

/**
 * TaskController handles the interaction between the user (or external system) and the TaskService.
 * It does not contain business logic; it delegates to the service and formats the output.
 */
class TaskController {
  /**
   * @param {TaskService} service - An instance of TaskService.
   */
  constructor(service) {
    this.service = service;
  }

  /**
   * Get all tasks and return them as an array of plain objects.
   * @returns {Promise<Array<Object>>}
   */
  async list() {
    const tasks = await this.service.getAllTasks();
    return tasks.map(task => task.toObject());
  }

  /**
   * Get a task by ID.
   * @param {string} id
   * @returns {Promise<Object|null>}
   */
  async get(id) {
    const task = await this.service.getTaskById(id);
    return task ? task.toObject() : null;
  }

  /**
   * Create a new task from the given data.
   * @param {Object} data - Should contain id and title.
   * @returns {Promise<Object>}
   */
  async create(data) {
    try {
      const task = await this.service.createTask(data);
      return task.toObject();
    } catch (error) {
      // Re-throw a more specific error or let it bubble up.
      throw new Error(`Failed to create task: ${error.message}`);
    }
  }

  /**
   * Update a task by ID with the given updates.
   * @param {string} id
   * @param {Object} updates
   * @returns {Promise<Object|null>}
   */
  async update(id, updates) {
    try {
      const task = await this.service.updateTask(id, updates);
      return task ? task.toObject() : null;
    } catch (error) {
      throw new Error(`Failed to update task: ${error.message}`);
    }
  }

  /**
   * Delete a task by ID.
   * @param {string} id
   * @returns {Promise<boolean>}
   */
  async remove(id) {
    return this.service.deleteTask(id);
  }
}

module.exports = TaskController;