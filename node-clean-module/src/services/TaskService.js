const TaskRepository = require('../storage/TaskRepository');

/**
 * TaskService contains the business logic for task management.
 * It depends on a TaskRepository instance for data persistence.
 */
class TaskService {
  /**
   * @param {TaskRepository} repository - An instance of TaskRepository.
   */
  constructor(repository) {
    this.repository = repository;
  }

  /**
   * Get all tasks.
   * @returns {Promise<Array<Task>>}
   */
  async getAllTasks() {
    return this.repository.findAll();
  }

  /**
   * Get a task by its ID.
   * @param {string} id
   * @returns {Promise<Task|null>}
   */
  async getTaskById(id) {
    return this.repository.findById(id);
  }

  /**
   * Create a new task.
   * @param {Object} taskData - The data for the new task (must include id and title).
   * @returns {Promise<Task>}
   */
  async createTask(taskData) {
    const task = new (require('../models/Task'))(taskData);
    return this.repository.save(task);
  }

  /**
   * Update an existing task.
   * @param {string} id - The ID of the task to update.
   * @param {Object} updates - The fields to update.
   * @returns {Promise<Task|null>} The updated task, or null if not found.
   */
  async updateTask(id, updates) {
    const task = await this.repository.findById(id);
    if (!task) {
      return null;
    }
    // Create a new task instance with merged data (validation will occur in Task constructor)
    const updatedTaskData = {
      id: task.id,
      title: updates.title !== undefined ? updates.title : task.title,
      description: updates.description !== undefined ? updates.description : task.description,
      completed: updates.completed !== undefined ? updates.completed : task.completed,
      createdAt: task.createdAt, // keep original creation date
    };
    const updatedTask = new (require('../models/Task'))(updatedTaskData);
    return this.repository.save(updatedTask);
  }

  /**
   * Delete a task by its ID.
   * @param {string} id
   * @returns {Promise<boolean>}
   */
  async deleteTask(id) {
    return this.repository.deleteById(id);
  }
}

module.exports = TaskService;