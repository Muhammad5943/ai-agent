const { createTaskController } = require('./src/index');

async function runExample() {
  // Create a controller with a temporary storage file
  const controller = createTaskController('./example-tasks.json');

  try {
    console.log('Creating a new task...');
    const task = await controller.create({
      id: 'task-1',
      title: 'Learn modular Node.js architecture',
      description: 'Understand separation of concerns and dependency injection',
      completed: false,
    });
    console.log('Created task:', task);

    console.log('\\nGetting task by ID...');
    const fetched = await controller.get('task-1');
    console.log('Fetched task:', fetched);

    console.log('\\nUpdating task...');
    const updated = await controller.update('task-1', {
      completed: true,
      description: 'Mastered modular Node.js architecture!',
    });
    console.log('Updated task:', updated);

    console.log('\\nListing all tasks...');
    const allTasks = await controller.list();
    console.log('All tasks:', allTasks);

    console.log('\\nDeleting task...');
    const deleted = await controller.remove('task-1');
    console.log('Deleted:', deleted);

    console.log('\\nListing all tasks after deletion...');
    const remaining = await controller.list();
    console.log('Remaining tasks:', remaining);
  } catch (error) {
    console.error('Error:', error.message);
  }
}

runExample();